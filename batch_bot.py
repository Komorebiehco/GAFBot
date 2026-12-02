import asyncio
import html
import logging
import os
import tempfile
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from account_import import import_account_archive
from batch_service import (
    due_periodic_kick_account_ids,
    pending_kick_account_ids,
    record_periodic_kick_result,
    run_kick,
    run_two_fa,
    summary,
)
from proxy_pool import sample_test_and_prune
from supabase_store import StoreError, store


logger = logging.getLogger(__name__)
MAX_ZIP_SIZE = min(int(os.getenv("BATCH_MAX_ZIP_SIZE", str(50 * 1024 * 1024))), 50 * 1024 * 1024)
ADMIN_IDS = {
    value.strip()
    for value in os.getenv("ADMIN_ID", "").split(",")
    if value.strip().isdigit()
}


LAST_AUTO_RETRY_SCAN = 0.0
AUTO_JOB_RUNNING = False
LAST_AUTO_PROXY_SCAN = 0.0
AUTO_PROXY_JOB_RUNNING = False


def automation_settings():
    return store.load_automation_settings()


def back_button():
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("返回主菜单", callback_data="back_to_main")]]
    )


async def show_batch_import_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    settings = automation_settings()
    kick_note = "导入流水线会自动踢除其他设备。" if settings["auto_kick_devices"] else "自动踢设备当前已关闭。"
    retry_note = f"失败任务会在 {settings['retry_hours']} 小时后自动重试。" if settings["auto_kick_retry"] else "失败自动重试当前已关闭。"
    context.user_data["batch_state"] = "waiting_zip"
    context.user_data.pop("batch_account_ids", None)
    await query.edit_message_text(
        "<b>批量导入流水线</b>\n\n"
        "上传一个包含 .session、配套 JSON 或 tdata 的 ZIP。导入后可统一修改 2FA，"
        f"并按账号顺序处理账号。{kick_note}{retry_note}",
        parse_mode=ParseMode.HTML,
        reply_markup=back_button(),
    )


async def handle_batch_import_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    document = update.message.document
    if not document.file_name or not document.file_name.lower().endswith(".zip"):
        await update.message.reply_text("请上传 ZIP 账号包。", reply_markup=back_button())
        return
    if document.file_size and document.file_size > MAX_ZIP_SIZE:
        await update.message.reply_text("ZIP 不能超过 50 MB。", reply_markup=back_button())
        return

    status_message = await update.message.reply_text("正在安全导入并写入 Supabase...")
    archive_path = None
    try:
        with tempfile.NamedTemporaryFile(prefix="gafbot-batch-", suffix=".zip", delete=False) as handle:
            archive_path = handle.name
        telegram_file = await context.bot.get_file(document.file_id)
        await telegram_file.download_to_drive(archive_path)
        if os.path.getsize(archive_path) > MAX_ZIP_SIZE:
            raise ValueError("ZIP 不能超过 50 MB")
        result = await import_account_archive(
            archive_path,
            str(update.effective_user.id),
            mode="from_json",
        )
    except Exception as exc:
        logger.exception("Telegram batch import failed")
        await status_message.edit_text(
            f"导入失败：{html.escape(str(exc)[:120] or type(exc).__name__)}",
            parse_mode=ParseMode.HTML,
            reply_markup=back_button(),
        )
        context.user_data.pop("batch_state", None)
        return
    finally:
        if archive_path:
            try:
                os.remove(archive_path)
            except OSError:
                pass

    account_ids = [
        item["account_id"]
        for item in result.get("results", [])
        if item.get("ok") and item.get("account_id")
    ]
    if not account_ids:
        await status_message.edit_text(
            f"未导入有效账号，失败 {result.get('failed', 0)} 个。",
            reply_markup=back_button(),
        )
        context.user_data.pop("batch_state", None)
        return
    context.user_data["batch_account_ids"] = account_ids
    context.user_data["batch_state"] = "waiting_2fa"
    await status_message.edit_text(
        f"已导入 {len(account_ids)} 个账号，失败 {result.get('failed', 0)} 个。\n\n"
        "发送新的 2FA 密码后开始流水线；发送 <code>0</code> 可跳过修改 2FA，直接踢设备。",
        parse_mode=ParseMode.HTML,
        reply_markup=back_button(),
    )


async def handle_batch_2fa_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    value = (update.message.text or "").strip()
    if value != "0" and (len(value) < 4 or len(value) > 256 or "\n" in value or "\r" in value):
        await update.message.reply_text("2FA 密码长度需为 4-256 位，发送 0 可跳过。")
        return
    account_ids = list(context.user_data.get("batch_account_ids") or [])
    if not account_ids:
        context.user_data.pop("batch_state", None)
        await update.message.reply_text("本次导入状态已失效，请重新上传账号包。")
        return
    context.user_data["batch_state"] = "running"
    progress = await update.message.reply_text("批量流水线已启动...")
    asyncio.create_task(
        run_pipeline(update, context, progress, account_ids, None if value == "0" else value)
    )


async def run_pipeline(update, context, progress_message, account_ids, new_two_fa):
    actor = str(update.effective_user.id)
    try:
        from feature_controls import load_features
        enabled = (await asyncio.to_thread(load_features, store))["enabled"]
        two_fa_results = []
        if new_two_fa and enabled["change_2fa"]:
            async def two_fa_progress(index, total, _result):
                await progress_message.edit_text(f"正在修改 2FA：{index}/{total}")

            two_fa_results = await run_two_fa(account_ids, new_two_fa, actor, two_fa_progress)

        async def kick_progress(index, total, _result):
            await progress_message.edit_text(f"正在踢除其他设备：{index}/{total}")

        settings = automation_settings()
        settings["auto_kick_devices"] = settings["auto_kick_devices"] and enabled["kick_devices"]
        kick_results = []
        if settings["auto_kick_devices"]:
            kick_results = await run_kick(account_ids, actor, kick_progress)
        kick_note = (
            f"踢设备成功：{sum(item['ok'] for item in kick_results)} / {len(kick_results)}\n"
            if settings["auto_kick_devices"]
            else "自动踢设备：已跳过\n"
        )
        retry_note = (
            f"失败的踢设备任务会在 {settings['retry_hours']} 小时后自动重试。"
            if settings["auto_kick_retry"]
            else "踢设备失败自动重试当前已关闭。"
        )
        await progress_message.edit_text(
            "<b>批量流水线完成</b>\n\n"
            f"导入账号：{len(account_ids)}\n"
            f"2FA 成功：{sum(item['ok'] for item in two_fa_results)} / {len(two_fa_results)}\n"
            + kick_note
            + "\n"
            + retry_note,
            parse_mode=ParseMode.HTML,
            reply_markup=back_button(),
        )
    except Exception:
        logger.exception("Telegram batch pipeline failed")
        await progress_message.edit_text("批量流水线异常，请查看 /batchstatus。", reply_markup=back_button())
    finally:
        context.user_data.pop("batch_state", None)
        context.user_data.pop("batch_account_ids", None)


async def cmd_kickall(update: Update, context: ContextTypes.DEFAULT_TYPE):
    actor = str(update.effective_user.id)
    if actor not in ADMIN_IDS:
        await update.message.reply_text("仅管理员可用。")
        return
    from feature_controls import bot_feature_allowed
    if not await bot_feature_allowed(update, "kick_devices"):
        return
    account_ids = pending_kick_account_ids(force=True)
    if not account_ids:
        await update.message.reply_text("没有待处理的踢设备账号。")
        return
    message = await update.message.reply_text(f"正在重试 {len(account_ids)} 个账号...")

    async def progress(index, total, _result):
        await message.edit_text(f"正在重试踢设备：{index}/{total}")

    results = await run_kick(account_ids, actor, progress)
    await message.edit_text(
        f"踢设备重试完成：成功 {sum(item['ok'] for item in results)}，失败 {sum(not item['ok'] for item in results)}。"
    )


async def cmd_batchstatus(update: Update, context: ContextTypes.DEFAULT_TYPE):
    actor = str(update.effective_user.id)
    if actor not in ADMIN_IDS:
        await update.message.reply_text("仅管理员可用。")
        return
    status = summary()
    await update.message.reply_text(
        "<b>账号库状态</b>\n"
        f"账号总数：{status['total']}\n"
        f"2FA：成功 {status['twofa_done']} / 失败 {status['twofa_failed']} / 未处理 {status['twofa_pending']}\n"
        f"踢设备：成功 {status['kick_success']} / 失败 {status['kick_failed']} / 未处理 {status['kick_pending']}",
        parse_mode=ParseMode.HTML,
    )


async def auto_retry_job(context: ContextTypes.DEFAULT_TYPE):
    global AUTO_JOB_RUNNING, LAST_AUTO_RETRY_SCAN
    settings = automation_settings()
    periodic_enabled = settings.get("auto_kick_devices") is True
    retry_enabled = settings.get("auto_kick_retry") is True
    if not periodic_enabled and not retry_enabled:
        LAST_AUTO_RETRY_SCAN = 0.0
        logger.info("Automatic kick scheduling is disabled")
        return
    from feature_controls import FeatureDisabled, require_features
    try:
        await asyncio.to_thread(require_features, store, "kick_devices")
    except (FeatureDisabled, StoreError):
        logger.info("Automatic kick paused by feature settings")
        return
    if AUTO_JOB_RUNNING:
        logger.info("Automatic kick scan skipped because the previous scan is still running")
        return
    now = time.monotonic()
    if LAST_AUTO_RETRY_SCAN and now - LAST_AUTO_RETRY_SCAN < settings["scan_interval_seconds"]:
        return
    LAST_AUTO_RETRY_SCAN = now
    AUTO_JOB_RUNNING = True
    try:
        actor = next(iter(ADMIN_IDS), None)
        if retry_enabled:
            account_ids = pending_kick_account_ids(force=False)
        else:
            account_ids = []
        if account_ids:
            results = await run_kick(
                account_ids,
                actor,
                auto_retry=True,
            )
            logger.info("Automatic kick retry finished: %s/%s", sum(item["ok"] for item in results), len(results))
        if periodic_enabled:
            periodic_ids = [
                account_id
                for account_id in due_periodic_kick_account_ids()
                if account_id not in set(account_ids)
            ]
            if periodic_ids:
                results = await run_kick(
                    periodic_ids,
                    actor,
                    source="periodic_kick",
                )
                for result in results:
                    try:
                        record_periodic_kick_result(
                            result["account_id"],
                            result,
                            settings,
                            actor,
                        )
                    except Exception:
                        logger.exception(
                            "Failed to persist periodic kick state for %s",
                            result.get("account_id"),
                        )
                logger.info(
                    "Periodic kick finished: %s/%s",
                    sum(item["ok"] for item in results),
                    len(results),
                )
    except Exception:
        logger.exception("Automatic kick scan failed")
    finally:
        AUTO_JOB_RUNNING = False


async def auto_proxy_check_job(context: ContextTypes.DEFAULT_TYPE):
    global AUTO_PROXY_JOB_RUNNING, LAST_AUTO_PROXY_SCAN
    settings = automation_settings()
    if settings.get("auto_proxy_check") is not True:
        LAST_AUTO_PROXY_SCAN = 0.0
        return
    if AUTO_PROXY_JOB_RUNNING:
        logger.info("Automatic proxy check skipped because the previous check is still running")
        return
    interval_seconds = max(
        60, int(settings.get("proxy_check_interval_minutes", 30)) * 60
    )
    now = time.monotonic()
    if LAST_AUTO_PROXY_SCAN and now - LAST_AUTO_PROXY_SCAN < interval_seconds:
        return
    LAST_AUTO_PROXY_SCAN = now
    AUTO_PROXY_JOB_RUNNING = True
    try:
        actor = next(iter(ADMIN_IDS), None)
        sample_size = int(settings.get("proxy_check_sample_size", 50))
        result = await asyncio.to_thread(
            sample_test_and_prune,
            store,
            sample_size,
            actor,
            None,
            None,
            None,
            False,
        )
        if result.get("full_failure_protected"):
            logger.warning(
                "Automatic proxy check protected a full-failure sample: sampled=%s failed=%s",
                result["sampled"],
                result["failed"],
            )
        else:
            logger.info(
                "Automatic proxy check finished: sampled=%s connected=%s deleted=%s",
                result["sampled"],
                result["connected"],
                result["deleted"],
            )
    except Exception:
        logger.exception("Automatic proxy check failed")
    finally:
        AUTO_PROXY_JOB_RUNNING = False

import asyncio
import os
from datetime import datetime, timedelta, timezone

from supabase_store import store


def _parse_time(value):
    if not value:
        return None
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _next_retry():
    retry_hours = store.load_automation_settings()["retry_hours"]
    return (datetime.now(timezone.utc) + timedelta(hours=retry_hours)).isoformat()


def _operation(account, name):
    return (account.get("operations") or {}).get(name) or {}


def summary(accounts=None):
    accounts = accounts if accounts is not None else store.list_accounts()
    result = {
        "total": len(accounts),
        "twofa_done": 0,
        "twofa_failed": 0,
        "twofa_pending": 0,
        "kick_success": 0,
        "kick_failed": 0,
        "kick_pending": 0,
    }
    for account in accounts:
        twofa = _operation(account, "two_fa").get("status")
        kick = _operation(account, "kick_devices").get("status")
        result[
            "twofa_done" if twofa == "success" else "twofa_failed" if twofa == "failed" else "twofa_pending"
        ] += 1
        result[
            "kick_success" if kick == "success" else "kick_failed" if kick == "failed" else "kick_pending"
        ] += 1
    return result


def pending_kick_account_ids(force=False, account_ids=None):
    requested = set(account_ids or [])
    now = datetime.now(timezone.utc)
    pending = []
    for account in store.list_accounts():
        if requested and account["id"] not in requested:
            continue
        operation = _operation(account, "kick_devices")
        detail = operation.get("detail") or {}
        if detail.get("source") != "telegram_batch":
            continue
        if operation.get("status") == "pending" and not force:
            continue
        if operation.get("status") == "success":
            continue
        retry_at = _parse_time(detail.get("next_retry_at"))
        if force or retry_at is None or retry_at <= now:
            pending.append(account["id"])
    return pending


def schedule_kick_retry(account_ids):
    retry_at = _next_retry()
    for account_id in account_ids:
        store.account_operation_start(
            account_id,
            "kick_devices",
            "等待批量流水线处理",
            {"source": "telegram_batch", "next_retry_at": retry_at},
        )


async def change_two_fa(account_id, new_two_fa, actor):
    from feature_controls import require_features
    await asyncio.to_thread(require_features, store, "change_2fa")
    from xiugai2fa import check_session_2fa

    store.account_operation_start(account_id, "two_fa", "正在修改 2FA")
    store.operation_start("two_fa", 1)
    try:
        with store.materialize_account(account_id) as (row, session_path, json_path):
            config = row["config"]
            old_two_fa = next(
                (
                    str(config.get(key))
                    for key in ("two_fa", "twofa", "2fa", "2FA", "password")
                    if config.get(key)
                ),
                None,
            )
            api_id = int(config.get("app_id") or os.getenv("TELEGRAM_APP_ID"))
            api_hash = str(config.get("app_hash") or os.getenv("TELEGRAM_APP_HASH"))
            result = await check_session_2fa(
                session_path,
                json_path,
                api_id,
                api_hash,
                old_2fa=old_two_fa,
                new_2fa=new_two_fa,
                mode="manual" if old_two_fa else "auto",
            )
        succeeded = result.get("status") in {"success", "reset_success"}
        message = result.get("message") or "2FA 操作已完成"
        if result.get("phone"):
            config["phone"] = result["phone"]
        if succeeded:
            config["two_fa"] = result.get("new_2fa_set") or ""
            for key in ("twofa", "2fa", "2FA", "password"):
                config.pop(key, None)
        if succeeded or result.get("phone"):
            store.update_account_config(account_id, config, actor, "account.batch_two_fa.config")
        store.account_operation_complete(
            account_id,
            "two_fa",
            succeeded,
            message,
            {"source": "telegram_batch", "result_status": result.get("status")},
        )
        store.operation_complete("two_fa", succeeded)
        return {"account_id": account_id, "ok": succeeded, "message": message}
    except Exception as exc:
        message = f"2FA 操作失败：{type(exc).__name__}"
        try:
            store.account_operation_complete(
                account_id, "two_fa", False, message, {"source": "telegram_batch"}
            )
            store.operation_complete("two_fa", False)
        except Exception:
            pass
        return {"account_id": account_id, "ok": False, "message": message}


async def kick_account(account_id, actor, auto_retry=False, source="telegram_batch"):
    from feature_controls import require_features
    await asyncio.to_thread(require_features, store, "kick_devices")
    from tishebei import check_session_kick

    store.account_operation_start(
        account_id,
        "kick_devices",
        "正在踢除其他设备",
        {"source": source, "auto_retry": bool(auto_retry)},
    )
    store.operation_start("kick_devices", 1)
    try:
        with store.materialize_account(account_id) as (row, session_path, json_path):
            config = row["config"]
            api_id = int(config.get("app_id") or os.getenv("TELEGRAM_APP_ID"))
            api_hash = str(config.get("app_hash") or os.getenv("TELEGRAM_APP_HASH"))
            result = await check_session_kick(session_path, json_path, api_id, api_hash)
        succeeded = result.get("status") == "success"
        message = result.get("message") or "踢设备操作已完成"
        if result.get("phone"):
            config["phone"] = result["phone"]
            store.update_account_config(account_id, config, actor, "account.batch_kick.config")
        detail = {
            "source": source,
            "auto_retry": bool(auto_retry),
            "result_status": result.get("status"),
        }
        if not succeeded and source == "telegram_batch":
            detail["next_retry_at"] = _next_retry()
        store.account_operation_complete(
            account_id, "kick_devices", succeeded, message, detail
        )
        store.operation_complete("kick_devices", succeeded)
        store.update_account_status(
            account_id,
            "alive" if succeeded else "warning",
            message,
            actor,
            "account.batch_kick",
        )
        return {"account_id": account_id, "ok": succeeded, "message": message, **detail}
    except Exception as exc:
        message = f"踢设备失败：{type(exc).__name__}"
        detail = {
            "source": source,
            "auto_retry": bool(auto_retry),
        }
        if source == "telegram_batch":
            detail["next_retry_at"] = _next_retry()
        try:
            store.account_operation_complete(account_id, "kick_devices", False, message, detail)
            store.operation_complete("kick_devices", False)
        except Exception:
            pass
        return {"account_id": account_id, "ok": False, "message": message, **detail}


async def run_two_fa(account_ids, new_two_fa, actor, progress=None):
    results = []
    for index, account_id in enumerate(account_ids, 1):
        result = await change_two_fa(account_id, new_two_fa, actor)
        results.append(result)
        if progress:
            await progress(index, len(account_ids), result)
        await asyncio.sleep(0.5)
    return results


async def run_kick(
    account_ids,
    actor,
    progress=None,
    auto_retry=False,
    source="telegram_batch",
):
    results = []
    for index, account_id in enumerate(account_ids, 1):
        result = await kick_account(
            account_id,
            actor,
            auto_retry=auto_retry,
            source=source,
        )
        results.append(result)
        if progress:
            await progress(index, len(account_ids), result)
        await asyncio.sleep(0.5)
    return results


def due_periodic_kick_account_ids(accounts=None, now=None):
    accounts = accounts if accounts is not None else store.list_accounts()
    now = now or datetime.now(timezone.utc)
    due = []
    for account in accounts:
        periodic = account.get("periodic_kick") or {}
        if periodic.get("enabled") is not True:
            continue
        try:
            next_at = _parse_time(periodic.get("next_at"))
            if next_at is not None and next_at.tzinfo is None:
                next_at = next_at.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            next_at = None
        if next_at is None or next_at <= now:
            due.append(account["id"])
    return due


def record_periodic_kick_result(account_id, result, settings, actor=None, now=None):
    now = now or datetime.now(timezone.utc)
    row = store.get_account(account_id)
    config = dict(row.get("config") or {})
    enabled = config.get("periodic_kick_enabled") is True
    interval = config.get("periodic_kick_interval_hours")
    if isinstance(interval, bool) or not isinstance(interval, (int, float)) or not 1 <= interval <= 168:
        interval = settings.get("periodic_kick_hours", 24)
    delay_hours = interval if result.get("ok") else settings.get("retry_hours", 12)
    config["periodic_kick_last_at"] = now.isoformat()
    config["periodic_kick_last_status"] = "success" if result.get("ok") else "failed"
    config["periodic_kick_last_message"] = str(result.get("message") or "")[:500]
    config["periodic_kick_next_at"] = (
        (now + timedelta(hours=delay_hours)).isoformat() if enabled else None
    )
    store.update_account_config(
        account_id,
        config,
        actor,
        "account.periodic_kick.result",
    )
    return config

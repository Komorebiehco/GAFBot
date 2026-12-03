"""Persistent controls for new tasks, shared by the panel and Telegram Bot."""
import hashlib
import json
import os
import re
import secrets
import threading
from contextlib import contextmanager
from pathlib import Path

from supabase_store import StoreError, iso_now

SETTINGS_OBJECT = "settings/features.json.enc"
_LOCK = threading.Lock()
FEATURES = [
    ("account_login", "账号登录", "手机号与扫码登录", "bot + panel", "log-in", "accounts"),
    ("check_active", "账号检查", "检查账号会话状态", "bot + panel", "scan-line", "accounts"),
    ("change_2fa", "修改 2FA", "设置账号两步验证密码", "bot + panel", "key-round", "security"),
    ("kick_devices", "踢其他设备", "移除其他登录设备", "bot + panel", "monitor-x", "security"),
    ("prevent_recovery", "防止找回", "生成新会话并替换旧会话", "bot + panel", "shield-check", "security"),
    ("privacy_config", "隐私配置", "管理手机号及资料可见性", "bot + panel", "eye-off", "security"),
    ("convert_api", "转 API", "生成与更新接码链接", "bot + panel", "link", "accounts"),
    ("batch_import", "导入账号", "ZIP 号包与手机号批量导入", "bot + panel", "import", "accounts"),
    ("join_group", "统一加入群组", "所选账号加入同一个群组", "panel", "users-round", "accounts"),
    ("export_session", "导出 Session/JSON", "导出账号库中的当前会话", "panel", "download", "files"),
    ("merge_packs", "整合号包", "合并多个 ZIP 号包", "bot + panel", "combine", "files"),
    ("unpack_tool", "拆包工具", "按数量拆分账号包", "bot + panel", "split", "files"),
    ("format_convert", "格式互转", "Session 与 Tdata 格式转换", "bot + panel", "repeat", "files"),
    ("bidirectional_test", "双向测试", "检查账号通信能力", "bot + panel", "messages-square", "accounts"),
    ("check_ban", "号码筛 BAN", "检查号码限制状态", "bot + panel", "list-filter", "accounts"),
    ("check_material", "筛料能力", "检查账号资料能力", "bot + panel", "contact", "accounts"),
    ("regtime", "注册时间", "查询账号注册时间", "bot + panel", "calendar-days", "accounts"),
    ("okpay_balance", "OKPay 余额", "查询账号币种余额", "panel", "wallet", "accounts"),
    ("clean_account", "清理账号", "退出群组频道，清理联系人与聊天", "bot + panel", "brush", "security"),
    ("destroy_session", "销毁会话", "注销指定账号会话", "bot + panel", "circle-x", "security"),
    ("passkey", "Passkey", "创建密钥或使用密钥登录", "bot + panel", "fingerprint", "security"),
    ("vip_management", "VIP 用户管理", "设置 Bot 用户 VIP / FREE 权限", "bot + panel", "users", "admin"),
    ("broadcast", "管理员广播", "向 Bot 用户发送广播", "bot + panel", "megaphone", "admin"),
]
LABELS = {row[0]: row[1] for row in FEATURES}
TOOL_FEATURES = {
    "join_group": "join_group",
    "bidirectional": "bidirectional_test", "privacy": "privacy_config", "material": "check_material",
    "clean": "clean_account", "destroy": "destroy_session", "passkey_create": "passkey",
    "export_material": "export_session", "merge": "merge_packs", "unpack": "unpack_tool",
    "session_to_tdata": "format_convert", "tdata_to_session": "format_convert",
    "check_ban": "check_ban", "passkey_login": "passkey", "regtime": "regtime",
}
ENDPOINT_FEATURES = {
    "import_accounts_api": ("batch_import",), "start_phone_login_api": ("account_login",),
    "start_phone_batch_login_api": ("batch_import", "account_login"),
    "submit_phone_login_api": ("account_login",), "probe_code_source_api": ("account_login",),
    "check_account_api": ("check_active",), "kick_account_api": ("kick_devices",),
    "two_fa_account_api": ("change_2fa",), "prevent_recovery_account_api": ("prevent_recovery",),
    "okpay_balance_account_api": ("okpay_balance",), "rotate_link_api": ("convert_api",),
    "current_link_api": ("convert_api",), "update_user_api": ("vip_management",),
    "create_broadcast_job_api": ("broadcast",),
}


class FeatureConflict(ValueError):
    pass


class FeatureDisabled(ValueError):
    pass


@contextmanager
def settings_write_lock():
    # Coordinates panel workers on this single Render instance.
    with _LOCK, Path(__file__).with_name(".feature-settings.lock").open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            lock = lambda: msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            unlock = lambda: msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            lock = lambda: fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            unlock = lambda: fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        try:
            lock()
        except OSError:
            raise FeatureConflict("设置正在保存，请稍后重试") from None
        try:
            yield
        finally:
            handle.seek(0)
            unlock()


def load_features(store):
    store.require_configured()
    try:
        raw = store._storage_request("GET", SETTINGS_OBJECT, allow_missing=True, fresh=True)
        if raw is None:
            return {"version": 1, "revision": "0", "enabled": {key: True for key in LABELS}}
        saved = store._decrypt_json(raw.decode())
        if (not isinstance(saved, dict) or saved.get("version") != 1
                or not isinstance(saved.get("revision"), str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", saved["revision"])
                or not isinstance(saved.get("enabled"), dict)
                or any(not isinstance(value, bool) for value in saved["enabled"].values())):
            raise ValueError()
        saved["enabled"] = {**{key: True for key in LABELS}, **saved["enabled"]}
        return saved
    except Exception:
        raise StoreError("功能设置读取失败，请刷新后重试") from None


def require_features(store, *keys):
    if not keys:
        return
    saved = load_features(store)
    for key in keys:
        if key not in LABELS:
            raise ValueError("未知功能")
        if saved["enabled"][key] is not True:
            raise FeatureDisabled(f"{LABELS[key]}已关闭，请在功能中心启用")


def update_feature(store, key, body, actor):
    if key not in LABELS or not isinstance(body, dict) or type(body.get("enabled")) is not bool:
        raise ValueError("功能开关格式无效")
    with settings_write_lock():
        saved = load_features(store)
        if body.get("revision") != saved["revision"]:
            raise FeatureConflict("功能设置已被更新，请刷新后重试")
        saved["enabled"][key] = body["enabled"]
        saved.update(revision=secrets.token_hex(16), updated_at=iso_now())
        try:
            store._storage_request("POST", SETTINGS_OBJECT, store._encrypt_json(saved).encode())
            verified = load_features(store)
            if verified != saved:
                raise ValueError()
        except Exception:
            raise StoreError("保存结果未确认，请刷新核对后再操作") from None
        store.audit(actor, "feature.update", key, {"enabled": body["enabled"]})
        return saved


def feature_rows(saved):
    return [dict(zip(("key", "label", "detail", "surface", "icon", "group"), row),
                 enabled=saved["enabled"][row[0]]) for row in FEATURES]


def settings_revision(settings):
    return hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()


def request_features(endpoint, body=None):
    if endpoint in {"create_account_tool_job_api", "create_file_tool_job_api"}:
        key = TOOL_FEATURES.get(body.get("tool")) if isinstance(body, dict) else None
        return (key,) if key else ()
    return ENDPOINT_FEATURES.get(endpoint, ())


def callback_feature(data):
    if data in LABELS:
        return data
    aliases = {"phone_login": "account_login", "qr_login": "account_login",
               "confirm_merge": "merge_packs", "test_bidirectional": "bidirectional_test",
               "check_regtime": "regtime", "recovery_skip_2fa": "prevent_recovery",
               "convert_session_to_tdata": "format_convert", "convert_tdata_to_session": "format_convert"}
    if data in aliases:
        return aliases[data]
    for prefix, key in (("2fa_", "change_2fa"), ("privacy_", "privacy_config"),
                        ("api_", "convert_api"), ("clean_", "clean_account"), ("passkey_", "passkey")):
        if data.startswith(prefix):
            return key
    return None


async def bot_feature_allowed(update, key):
    if not key:
        return True
    import asyncio
    from supabase_store import store
    try:
        await asyncio.to_thread(require_features, store, key)
        return True
    except (FeatureDisabled, StoreError) as exc:
        await update.effective_message.reply_text(str(exc))
        return False

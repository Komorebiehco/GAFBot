import asyncio
import ipaddress
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import requests

from account_import import _safe_extract
from supabase_store import StoreError, store


ACCOUNT_TOOLS = {
    "join_group",
    "bidirectional",
    "privacy",
    "material",
    "clean",
    "destroy",
    "passkey_create",
    "export_material",
}
FILE_TOOLS = {
    "merge",
    "unpack",
    "session_to_tdata",
    "tdata_to_session",
    "check_ban",
    "passkey_login",
    "regtime",
}
ACCOUNT_LIBRARY_FILE_TOOLS = {"merge", "unpack", "session_to_tdata"}
DESTRUCTIVE_ACCOUNT_TOOLS = {"clean", "destroy"}
JOB_TTL_SECONDS = 6 * 60 * 60
MAX_JOB_ACCOUNTS = 100
MAX_UPLOADS = 50
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
MAX_PHONE_BATCH_ENTRIES = 50
MAX_PHONE_BATCH_TEXT_LENGTH = 100_000
PHONE_BATCH_ITEM_TIMEOUT_SECONDS = 3 * 60
PHONE_BATCH_POLL_SECONDS = 3
PHONE_LOGIN_PROXY_ATTEMPTS = 3

JOBS = {}
JOBS_LOCK = threading.Lock()
ACTIVE_CLEANUP_ACCOUNTS = set()
ACTIVE_JOIN_ACCOUNTS = set()
LOGIN_CHALLENGES = {}
LOGIN_CHALLENGES_LOCK = threading.Lock()
LOGIN_CHALLENGE_TTL_SECONDS = 10 * 60
MAX_CODE_API_RESPONSE_BYTES = 64 * 1024


class PhoneLoginConnectionError(ConnectionError):
    """Raised when every proxy candidate and the direct fallback fail."""

    def __init__(self, attempts, cause=None):
        self.attempts = int(attempts)
        super().__init__(f"Telegram connection failed after {self.attempts} attempts")
        self.__cause__ = cause


def _now():
    return time.time()


def _remove_file(path):
    if not path:
        return
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


def _purge_expired_jobs():
    cutoff = _now() - JOB_TTL_SECONDS
    expired = []
    with JOBS_LOCK:
        for job_id, job in list(JOBS.items()):
            if job.get("created_at", 0) < cutoff:
                artifact = (job.get("artifact") or {}).get("path")
                expired.append((job_id, artifact))
        for job_id, _artifact in expired:
            JOBS.pop(job_id, None)
    for _job_id, artifact in expired:
        _remove_file(artifact)


def _new_job(actor, kind, tool, total):
    _purge_expired_jobs()
    job_id = secrets.token_urlsafe(12)
    with JOBS_LOCK:
        JOBS[job_id] = {
            "actor": str(actor),
            "kind": kind,
            "tool": tool,
            "status": "processing",
            "created_at": _now(),
            "progress": {"completed": 0, "total": int(total)},
            "result": {"total": int(total), "succeeded": 0, "failed": 0, "results": []},
        }
    return job_id


def _update_job(job_id, **values):
    with JOBS_LOCK:
        if job_id in JOBS:
            JOBS[job_id].update(values)


def _append_result(job_id, item):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return
        result = job["result"]
        result["results"].append(item)
        if (item.get("detail") or {}).get("join_status") == "pending_approval":
            result["pending"] = result.get("pending", 0) + 1
        elif item.get("ok"):
            result["succeeded"] += 1
        else:
            result["failed"] += 1
        job["progress"] = {
            "completed": len(result["results"]),
            "total": result["total"],
            "current": item.get("label") or item.get("account_id") or "",
        }


def job_for_actor(job_id, actor):
    _purge_expired_jobs()
    with JOBS_LOCK:
        source = JOBS.get(job_id)
        if not source or source.get("actor") != str(actor):
            return None
        job = dict(source)
        job["progress"] = dict(source.get("progress") or {})
        job["result"] = dict(source.get("result") or {})
        job["result"]["results"] = list((source.get("result") or {}).get("results") or [])
        artifact = dict(source.get("artifact") or {})
    job.pop("actor", None)
    job.pop("created_at", None)
    if artifact:
        artifact.pop("path", None)
        artifact["download_url"] = f"/api/tools/jobs/{job_id}/download"
        job["artifact"] = artifact
    return job


def artifact_for_actor(job_id, actor):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job or job.get("actor") != str(actor) or job.get("status") != "complete":
            return None
        artifact = dict(job.get("artifact") or {})
    path = artifact.get("path")
    return artifact if path and Path(path).is_file() else None


def start_account_job(actor, tool, account_ids, options):
    if tool not in ACCOUNT_TOOLS:
        raise ValueError("不支持的账号工具")
    account_ids = list(dict.fromkeys(str(value) for value in account_ids if value))
    if not account_ids or len(account_ids) > MAX_JOB_ACCOUNTS:
        raise ValueError("请选择 1 到 100 个账号")
    if tool in DESTRUCTIVE_ACCOUNT_TOOLS and options.get("confirmed") is not True:
        raise ValueError("请确认高影响操作")
    if tool == "join_group":
        from account_join import parse_group_target
        if options.get("confirmed") is not True:
            raise ValueError("请确认所选账号加入目标群组")
        parse_group_target(options.get("target"))
        interval = options.get("interval_seconds", 3)
        if type(interval) is not int or not 1 <= interval <= 300:
            raise ValueError("入群间隔须为 1 到 300 秒的整数")
        with JOBS_LOCK:
            if ACTIVE_JOIN_ACCOUNTS.intersection(account_ids):
                raise ValueError("所选账号已有入群任务正在运行，请等待完成")
            ACTIVE_JOIN_ACCOUNTS.update(account_ids)
    if tool == "clean":
        if options.get("clean_type", "all") not in {"account_data", "chats", "contacts", "passkeys", "all"}:
            raise ValueError("清理类型无效")
        with JOBS_LOCK:
            if ACTIVE_CLEANUP_ACCOUNTS.intersection(account_ids):
                raise ValueError("所选账号已有清理任务正在运行，请等待完成")
            ACTIVE_CLEANUP_ACCOUNTS.update(account_ids)
    try:
        job_id = _new_job(actor, "account", tool, len(account_ids))
        threading.Thread(
            target=_run_account_job,
            args=(job_id, str(actor), tool, account_ids, dict(options)),
            daemon=True,
            name=f"panel-account-tool-{job_id[:6]}",
        ).start()
    except Exception:
        if tool == "join_group":
            with JOBS_LOCK:
                ACTIVE_JOIN_ACCOUNTS.difference_update(account_ids)
        if tool == "clean":
            with JOBS_LOCK:
                ACTIVE_CLEANUP_ACCOUNTS.difference_update(account_ids)
        raise
    store.audit(actor, "panel.tool.start", tool, {"kind": "account", "count": len(account_ids)})
    return job_id


def start_file_job(actor, tool, uploads, options, source="upload", account_ids=None):
    if tool not in FILE_TOOLS:
        raise ValueError("不支持的文件工具")
    source = str(source or "upload")
    if source not in {"upload", "account_library"}:
        raise ValueError("文件来源无效")
    account_ids = list(dict.fromkeys(str(value) for value in (account_ids or []) if value))
    if source == "account_library":
        if tool not in ACCOUNT_LIBRARY_FILE_TOOLS:
            raise ValueError("当前工具不支持直接使用账号库")
        if uploads:
            raise ValueError("账号库来源不能同时上传文件")
        if not account_ids or len(account_ids) > MAX_JOB_ACCOUNTS:
            raise ValueError("请选择 1 到 100 个账号")
        total = len(account_ids)
    else:
        if account_ids:
            raise ValueError("上传来源不能同时选择账号库")
        if len(uploads) > MAX_UPLOADS:
            raise ValueError("一次最多上传 50 个文件")
        if tool != "check_ban" and not uploads:
            raise ValueError("请选择要处理的文件")
        total_bytes = sum(Path(item["path"]).stat().st_size for item in uploads)
        if total_bytes > MAX_UPLOAD_BYTES:
            raise ValueError("上传文件总计不能超过 200 MB")
        total = max(1, len(uploads))
    job_id = _new_job(actor, "file", tool, total)
    threading.Thread(
        target=_run_file_job,
        args=(job_id, str(actor), tool, list(uploads), dict(options), source, account_ids),
        daemon=True,
        name=f"panel-file-tool-{job_id[:6]}",
    ).start()
    store.audit(
        actor,
        "panel.tool.start",
        tool,
        {"kind": "file", "source": source, "files": len(uploads), "accounts": len(account_ids)},
    )
    return job_id


def _normalize_login_phone(value):
    phone = re.sub(r"\s+", "", str(value or "").strip())
    if not re.fullmatch(r"\+?[0-9]{7,15}", phone):
        raise ValueError("手机号格式无效")
    return phone


def _validate_code_api_url(value):
    url = str(value or "").strip()
    if not url:
        return None
    if len(url) > 2048 or any(char.isspace() for char in url):
        raise ValueError("验证码 API 地址格式无效")
    parsed = urlsplit(url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("验证码 API 地址必须是 HTTP 或 HTTPS URL")
    if parsed.username or parsed.password or parsed.fragment:
        raise ValueError("验证码 API 地址格式无效")
    host = parsed.hostname.lower().rstrip(".")
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise ValueError("验证码 API 地址不允许使用本机地址")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("验证码 API 端口无效") from exc
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("验证码 API 端口无效")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
    ):
        raise ValueError("验证码 API 地址不允许使用内网或本机 IP")
    return url


def _normalize_login_two_fa(value):
    text = str(value or "").strip()
    if not text:
        return None
    if len(text) > 256 or re.search(r"[\x00-\x1f\x7f]", text):
        raise ValueError("2FA 密码格式无效")
    return text


_PHONE_LOGIN_SPLIT = re.compile(r"\s*(?:\\\||\||\uff5c|\t|,|;|-{2,})\s*")
_PHONE_LOGIN_ORDINAL = re.compile(r"^(?:#\s*)?\d+[.)]?$", re.IGNORECASE)
_PHONE_LOGIN_TABLE_RULE = re.compile(r"^:?-{3,}:?$")


def _clean_phone_login_part(value):
    part = str(value or "").strip().lstrip("\ufeff")
    if len(part) >= 2 and part.startswith("`") and part.endswith("`"):
        part = part[1:-1].strip()
    if len(part) >= 4 and (
        (part.startswith("**") and part.endswith("**"))
        or (part.startswith("__") and part.endswith("__"))
    ):
        part = part[2:-2].strip()
    if len(part) >= 2 and part.startswith("<") and part.endswith(">"):
        part = part[1:-1].strip()
    if part.startswith("["):
        part = part[1:].strip()
    if part.endswith("]"):
        part = part[:-1].strip()
    return part.strip().strip("`")


def _is_phone_login_table_meta(parts):
    compact = [re.sub(r"\s+", "", part) for part in parts if part]
    if compact and all(_PHONE_LOGIN_TABLE_RULE.fullmatch(part) for part in compact):
        return True
    names = {re.sub(r"[\s_/-]", "", part).lower() for part in compact}
    return bool(names & {"phone", "phonenumber", "mobile", "手机号", "号码"}) and bool(
        names
        & {"url", "link", "codeurl", "取码链接", "接码链接", "链接", "api", "code"}
    )


def parse_phone_login_batch(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("请输入手机号和验证码 API 地址")
    if len(value) > MAX_PHONE_BATCH_TEXT_LENGTH:
        raise ValueError("批量登录文本不能超过 100000 个字符")
    raw_lines = [
        (index, line.strip())
        for index, line in enumerate(value.splitlines(), 1)
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if not raw_lines:
        raise ValueError("一次请输入 1 到 50 个账号")
    lines = []
    for line_number, raw_line in raw_lines:
        parts = [_clean_phone_login_part(part) for part in _PHONE_LOGIN_SPLIT.split(raw_line)]
        parts = [part for part in parts if part]
        if _is_phone_login_table_meta(parts) or all(
            _PHONE_LOGIN_ORDINAL.fullmatch(part) for part in parts
        ):
            continue
        if (
            len(parts) > 2
            and _PHONE_LOGIN_ORDINAL.fullmatch(parts[0])
            and len(re.sub(r"\D", "", parts[0])) <= 4
        ):
            parts = parts[1:]
        lines.append((line_number, parts))
    if not lines or len(lines) > MAX_PHONE_BATCH_ENTRIES:
        raise ValueError("一次请输入 1 到 50 个账号")
    entries = []
    seen = set()
    for line_number, parts in lines:
        if len(parts) < 2 or len(parts) > 4:
            raise ValueError(
                f"第 {line_number} 行格式无效，请使用 手机号----API地址[----2FA] 或 手机号|API地址[|2FA]"
            )
        phone_candidates = []
        phone_part_index = None
        for index, part in enumerate(parts):
            try:
                phone_candidates.append(_normalize_login_phone(part))
                phone_part_index = index if phone_part_index is None else phone_part_index
            except ValueError:
                continue
        if len(phone_candidates) != 1:
            raise ValueError(f"第 {line_number} 行：无法识别唯一手机号")
        phone = phone_candidates[0]
        candidates = [part for index, part in enumerate(parts) if index != phone_part_index]
        api_candidates = [
            candidate
            for candidate in candidates
            if urlsplit(candidate).scheme.lower() in {"http", "https"}
        ]
        if len(api_candidates) != 1:
            message = "缺少验证码 API 地址" if not api_candidates else "只能填写一个验证码 API 地址"
            raise ValueError(f"第 {line_number} 行：{message}")
        raw_url = api_candidates[0]
        remaining = [candidate for candidate in candidates if candidate != raw_url]
        if len(remaining) > 1:
            raise ValueError(f"第 {line_number} 行：只能填写一个 2FA 密码")
        raw_two_fa = remaining[0] if remaining else None
        try:
            code_api_url = _validate_code_api_url(raw_url)
            two_fa = _normalize_login_two_fa(raw_two_fa)
        except ValueError as exc:
            raise ValueError(f"第 {line_number} 行：{exc}") from exc
        if not code_api_url:
            raise ValueError(f"第 {line_number} 行缺少验证码 API 地址")
        if phone in seen:
            raise ValueError(f"第 {line_number} 行手机号重复")
        seen.add(phone)
        entry = {"phone": phone, "code_api_url": code_api_url}
        if two_fa:
            entry["two_fa"] = two_fa
        entries.append(entry)
    return entries


def _extract_login_code(value):
    if isinstance(value, dict):
        preferred = {"code", "sms_code", "verification_code", "telegram_code", "login_code"}
        for key, item in value.items():
            if str(key).lower() in preferred:
                code = _extract_login_code(item)
                if code:
                    return code
        for item in value.values():
            code = _extract_login_code(item)
            if code:
                return code
        return None
    if isinstance(value, (list, tuple)):
        for item in value:
            code = _extract_login_code(item)
            if code:
                return code
        return None
    text = str(value or "")
    match = re.search(r"(?<!\d)\d{5,6}(?!\d)", text)
    return match.group(0) if match else None


def _extract_login_two_fa(value):
    preferred = {"two_fa", "twofa", "2fa", "two_factor_password", "password"}
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in preferred and isinstance(item, (str, int, float)):
                text = str(item).strip()
                if text and len(text) <= 256 and not re.search(r"[\x00-\x1f\x7f]", text):
                    return text
        for item in value.values():
            found = _extract_login_two_fa(item)
            if found:
                return found
    elif isinstance(value, (list, tuple)):
        for item in value:
            found = _extract_login_two_fa(item)
            if found:
                return found
    return None


def _fetch_login_credentials(url):
    try:
        response = requests.get(
            url,
            headers={"Accept": "application/json,text/plain"},
            timeout=8,
            allow_redirects=False,
        )
        if not response.ok:
            raise ValueError("验证码 API 请求失败")
        content = response.content
    except (requests.RequestException, ValueError) as exc:
        if isinstance(exc, ValueError):
            raise
        raise ValueError("验证码 API 请求失败") from exc
    if len(content) > MAX_CODE_API_RESPONSE_BYTES:
        raise ValueError("验证码 API 返回内容过大")
    try:
        payload = response.json()
    except ValueError:
        payload = content.decode("utf-8", errors="replace")
    code = _extract_login_code(payload)
    if not code:
        # Keep the legacy requests path above so existing API integrations and
        # tests remain compatible, then fall back to the upstream provider
        # parser for HTML/TGHao pages.
        try:
            from codefetch import read_code

            code = asyncio.run(read_code(url, timeout=8))
        except Exception:
            code = None
        if not code:
            raise ValueError("验证码 API 返回内容中没有 5-6 位验证码")
    return code, _extract_login_two_fa(payload)


def _prepare_login_code_source(loop, url):
    if not url:
        return None
    try:
        from codefetch import prepare_code_source

        return loop.run_until_complete(prepare_code_source(url, timeout=8))
    except Exception as exc:
        raise ValueError(f"验证码 API 准备失败：{str(exc)[:180]}") from exc


def _fetch_login_code(url):
    code, _two_fa = _fetch_login_credentials(url)
    return code


def _login_result(message="", succeeded=0, failed=0, items=None):
    return {
        "total": 1,
        "succeeded": int(succeeded),
        "failed": int(failed),
        "message": str(message or ""),
        "results": list(items or []),
    }


def _set_login_job(job_id, status, message=None, error=None, result=None):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return
        if result is not None:
            job["result"] = result
        elif message is not None:
            job.setdefault("result", {})["message"] = str(message)[:300]
        job["status"] = status
        job["progress"] = {
            "completed": 1 if status == "complete" else 0,
            "total": 1,
            "current": str(message or "")[:200],
        }
        if error:
            job["error"] = str(error)[:300]
        else:
            job.pop("error", None)


def _proxy_login_dict(item):
    return {
        "proxy_type": "http",
        "addr": item["host"],
        "port": int(item["port"]),
        "username": item.get("username") or None,
        "password": item.get("password") or None,
        "rdns": True,
    }


def _login_proxy_candidates(limit=PHONE_LOGIN_PROXY_ATTEMPTS):
    try:
        from proxy_pool import load_pool

        now = int(time.time())
        items = []
        for item in load_pool(store).get("items") or []:
            try:
                if item.get("enabled") is not True:
                    continue
                expires_at = item.get("expires_at")
                if expires_at is not None and int(expires_at) <= now:
                    continue
                _proxy_login_dict(item)
            except (KeyError, TypeError, ValueError):
                continue
            items.append(item)
    except (KeyError, TypeError, ValueError, StoreError):
        items = []

    count = min(max(0, int(limit)), len(items))
    sampled = secrets.SystemRandom().sample(items, count) if count else []
    candidates = [_proxy_login_dict(item) for item in sampled]
    candidates.append(None)
    return candidates


def _login_proxy_dict():
    candidates = _login_proxy_candidates(1)
    return candidates[0] if candidates and candidates[0] is not None else None


def _build_login_client(session_path, proxy=None):
    from opentele.api import API
    from opentele.tl import TelegramClient

    api_id = int(os.getenv("TELEGRAM_APP_ID"))
    api_hash = os.getenv("TELEGRAM_APP_HASH")
    if not api_hash:
        raise ValueError("Telegram API 配置缺失")
    random_api = API.TelegramDesktop.Generate()
    random_api.api_id = api_id
    random_api.api_hash = api_hash
    client = TelegramClient(
        str(session_path),
        api=random_api,
        proxy=proxy,
        device_model=random_api.device_model,
        system_version=random_api.system_version,
        app_version=random_api.app_version,
        lang_code=random_api.lang_code,
        system_lang_code=random_api.system_lang_code,
    )
    return client, random_api, api_id, api_hash


def _is_login_connection_error(exc):
    if isinstance(exc, (ConnectionError, TimeoutError, OSError, asyncio.TimeoutError)):
        return True
    return type(exc).__name__ in {
        "ConnectionError",
        "ProxyConnectionError",
        "ProxyError",
        "TimeoutError",
    }


def _connect_login_client_with_retry(loop, session_path, phone):
    candidates = _login_proxy_candidates()
    last_error = None
    for proxy in candidates:
        client = None
        try:
            client, random_api, api_id, api_hash = _build_login_client(session_path, proxy=proxy)
            loop.run_until_complete(client.connect())
            if loop.run_until_complete(client.is_user_authorized()):
                raise ValueError("临时会话已经授权，请重新开始登录")
            loop.run_until_complete(client.send_code_request(phone))
            return client, random_api, api_id, api_hash
        except Exception as exc:
            last_error = exc
            if client is not None:
                try:
                    loop.run_until_complete(client.disconnect())
                except Exception:
                    pass
            if not _is_login_connection_error(exc):
                raise
    raise PhoneLoginConnectionError(len(candidates), last_error)


def _login_json_config(phone, me, random_api, api_id, api_hash, two_fa):
    reg_time = datetime.now().strftime("%Y-%m-%d")
    values = {
        "api_id": api_id,
        "api_hash": api_hash,
        "device_model": getattr(random_api, "device_model", "Desktop"),
        "system_version": getattr(random_api, "system_version", ""),
        "app_version": getattr(random_api, "app_version", ""),
        "system_lang_code": getattr(random_api, "system_lang_code", "en"),
        "lang_pack": getattr(random_api, "lang_pack", "tdesktop"),
        "lang_code": getattr(random_api, "lang_code", "en"),
        "pid": getattr(random_api, "pid", 0),
        "user_id": me.id,
        "phone": phone,
        "twofa": two_fa or "",
        "password": two_fa or "",
        "app_id": api_id,
        "app_hash": api_hash,
        "session_file": phone,
        "device": getattr(random_api, "device_model", "Desktop"),
        "username": getattr(me, "username", "") or "",
        "sex": None,
        "avatar": "img/default.png",
        "package_id": "",
        "installer": "",
        "ipv6": False,
        "SDK": getattr(random_api, "system_version", ""),
        "sdk": getattr(random_api, "system_version", ""),
        "system_lang_pack": getattr(random_api, "system_lang_code", "en"),
        "premium": bool(getattr(me, "premium", False)),
        "reg_time": reg_time,
    }
    return values


def _try_login_two_fa(loop, client, password):
    """Return the password when Telegram accepts it, otherwise None."""
    if not password:
        return None
    try:
        loop.run_until_complete(client.sign_in(password=password))
    except Exception:
        return None
    return str(password)


def _try_login_two_fa_candidates(loop, client, *passwords):
    attempted = []
    for password in passwords:
        password = _normalize_login_two_fa(password)
        if not password or password in attempted:
            continue
        attempted.append(password)
        accepted = _try_login_two_fa(loop, client, password)
        if accepted:
            return accepted, attempted
    return None, attempted


def _run_phone_login(job_id, actor, phone, code_api_url):
    from telethon.errors import SessionPasswordNeededError

    temp_dir = Path(tempfile.mkdtemp(prefix="gafbot-phone-login-"))
    session_path = temp_dir / f"{_safe_account_stem(phone)}.session"
    json_path = session_path.with_suffix(".json")
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    client = None
    try:
        with LOGIN_CHALLENGES_LOCK:
            challenge = LOGIN_CHALLENGES.get(job_id)
            if not challenge:
                raise ValueError("登录任务已过期")
        try:
            code_source = _prepare_login_code_source(loop, code_api_url)
        except ValueError as exc:
            # A provider outage must not prevent the user from entering a
            # manually received Telegram code.
            code_source = {"prepared": False, "error": str(exc)[:180]}
        with LOGIN_CHALLENGES_LOCK:
            challenge = LOGIN_CHALLENGES.get(job_id)
            if not challenge:
                raise ValueError("登录任务已过期")
            challenge["code_source"] = code_source
        client, random_api, api_id, api_hash = _connect_login_client_with_retry(
            loop,
            session_path,
            phone,
        )
        with LOGIN_CHALLENGES_LOCK:
            challenge = LOGIN_CHALLENGES.get(job_id)
            if not challenge:
                raise ValueError("登录任务已过期")
            challenge["client"] = client
        _set_login_job(job_id, "waiting_code", "验证码已发送", result=_login_result("验证码已发送"))
        deadline = time.time() + LOGIN_CHALLENGE_TTL_SECONDS
        two_fa = ""
        completed = False
        while time.time() < deadline:
            with LOGIN_CHALLENGES_LOCK:
                challenge = LOGIN_CHALLENGES.get(job_id)
                if not challenge:
                    raise ValueError("登录任务已过期")
                event = challenge["event"]
            event.wait(timeout=max(0.1, min(5, deadline - time.time())))
            with LOGIN_CHALLENGES_LOCK:
                challenge = LOGIN_CHALLENGES.get(job_id)
                if not challenge:
                    raise ValueError("登录任务已过期")
                action = challenge.get("action")
                payload = dict(challenge.get("payload") or {})
                challenge["action"] = None
                challenge["payload"] = None
                challenge["event"].clear()
            if not action:
                continue
            if action == "code":
                try:
                    loop.run_until_complete(client.sign_in(phone, payload["code"]))
                except SessionPasswordNeededError:
                    api_two_fa = payload.get("api_two_fa")
                    if not api_two_fa and code_api_url:
                        _set_login_job(job_id, "processing", "正在尝试读取验证码 API 中的 2FA", result=_login_result("正在尝试读取验证码 API 中的 2FA"))
                        try:
                            _ignored_code, api_two_fa = _fetch_login_credentials(code_api_url)
                        except ValueError:
                            api_two_fa = None
                    with LOGIN_CHALLENGES_LOCK:
                        challenge = LOGIN_CHALLENGES.get(job_id) or {}
                        prefilled_two_fa = challenge.get("two_fa")
                    accepted_two_fa, attempted_two_fa = _try_login_two_fa_candidates(
                        loop,
                        client,
                        api_two_fa,
                        prefilled_two_fa,
                    )
                    if accepted_two_fa:
                        two_fa = accepted_two_fa
                    if not two_fa:
                        message = (
                            "API 或预填的 2FA 不正确，请输入 2FA 密码"
                            if attempted_two_fa
                            else "账号需要 2FA，请输入 2FA 密码"
                        )
                        _set_login_job(job_id, "waiting_2fa", message, result=_login_result(message))
                        continue
                except Exception:
                    _set_login_job(job_id, "waiting_code", "验证码无效或已过期，请重试", result=_login_result("验证码无效或已过期，请重试"))
                    continue
            elif action == "two_fa":
                two_fa = payload["two_fa"]
                try:
                    loop.run_until_complete(client.sign_in(password=two_fa))
                except Exception:
                    _set_login_job(job_id, "waiting_2fa", "2FA 验证失败，请重试", result=_login_result("2FA 验证失败，请重试"))
                    continue
            else:
                continue

            me = loop.run_until_complete(client.get_me())
            if not me:
                raise ValueError("无法读取 Telegram 账号信息")
            json_data = _login_json_config(phone, me, random_api, api_id, api_hash, two_fa)
            json_path.write_text(json.dumps(json_data, ensure_ascii=False, indent=2), encoding="utf-8")
            loop.run_until_complete(client.disconnect())
            client = None
            config = dict(json_data)
            config["two_fa"] = two_fa
            created = store.create_account(str(session_path), config, actor)
            artifact_dir = temp_dir / "artifact"
            artifact_dir.mkdir()
            stem = _safe_account_stem(phone)
            shutil.copy2(session_path, artifact_dir / f"{stem}.session")
            shutil.copy2(json_path, artifact_dir / f"{stem}.json")
            zip_path = temp_dir / "session-json.zip"
            _zip_tree(artifact_dir, zip_path)
            artifact = _artifact_from_file(
                zip_path,
                f"{stem}_session_json_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip",
            )
            _set_login_job(
                job_id,
                "complete",
                "登录成功，Session/JSON 已保存",
                result=_login_result(
                    "登录成功，Session/JSON 已保存",
                    succeeded=1,
                    items=[{"label": phone, "account_id": created["id"], "ok": True, "message": "已保存到账号库"}],
                ),
            )
            _update_job(job_id, artifact=artifact)
            store.audit(actor, "panel.login.complete", created["id"], {"ok": True})
            completed = True
            break
        if not completed:
            _set_login_job(job_id, "failed", "登录验证码已超时", error="登录验证码已超时", result=_login_result("登录验证码已超时", failed=1))
            store.audit(actor, "panel.login.complete", "phone_to_session", {"ok": False, "reason": "timeout"})
    except PhoneLoginConnectionError as exc:
        message = "手机号登录失败：Telegram 连接失败，已自动尝试多个代理和直连，请检查代理池后重试"
        _set_login_job(
            job_id,
            "failed",
            message,
            error=message,
            result=_login_result(message, failed=1),
        )
        store.audit(
            actor,
            "panel.login.complete",
            "phone_to_session",
            {"ok": False, "error": "ConnectionError", "stage": "telegram_connect", "attempts": exc.attempts},
        )
    except Exception as exc:
        _set_login_job(job_id, "failed", "手机号登录失败", error=f"手机号登录失败：{type(exc).__name__}", result=_login_result("手机号登录失败", failed=1))
        store.audit(actor, "panel.login.complete", "phone_to_session", {"ok": False, "error": type(exc).__name__})
    finally:
        if client is not None:
            try:
                loop.run_until_complete(client.disconnect())
            except Exception:
                pass
        loop.close()
        with LOGIN_CHALLENGES_LOCK:
            LOGIN_CHALLENGES.pop(job_id, None)
        shutil.rmtree(temp_dir, ignore_errors=True)


def start_phone_login(actor, phone, code_api_url=None, two_fa=None):
    phone = _normalize_login_phone(phone)
    code_api_url = _validate_code_api_url(code_api_url)
    two_fa = _normalize_login_two_fa(two_fa)
    with LOGIN_CHALLENGES_LOCK:
        active = sum(1 for item in LOGIN_CHALLENGES.values() if item.get("actor") == str(actor))
        if active >= 3:
            raise ValueError("同时进行的手机号登录任务不能超过 3 个")
    job_id = _new_job(actor, "account_login", "phone_to_session", 1)
    with LOGIN_CHALLENGES_LOCK:
        LOGIN_CHALLENGES[job_id] = {
            "actor": str(actor),
            "phone": phone,
            "code_api_url": code_api_url,
            "two_fa": two_fa,
            "event": threading.Event(),
            "action": None,
            "payload": None,
            "expires_at": time.time() + LOGIN_CHALLENGE_TTL_SECONDS,
        }
    _set_login_job(job_id, "processing", "正在发送验证码", result=_login_result("正在发送验证码"))
    threading.Thread(
        target=_run_phone_login,
        args=(job_id, str(actor), phone, code_api_url),
        daemon=True,
        name=f"panel-phone-login-{job_id[:6]}",
    ).start()
    store.audit(actor, "panel.login.start", "phone_to_session", {"code_api": bool(code_api_url)})
    return job_id


def submit_phone_login(actor, job_id, code=None, two_fa=None):
    with LOGIN_CHALLENGES_LOCK:
        challenge = LOGIN_CHALLENGES.get(str(job_id))
        if not challenge or challenge.get("actor") != str(actor):
            raise ValueError("登录任务不存在或已过期")
        with JOBS_LOCK:
            job = JOBS.get(str(job_id)) or {}
            status = job.get("status")
        if status not in {"waiting_code", "waiting_2fa"}:
            raise ValueError("当前登录任务还不能提交验证信息")
        action = "two_fa" if status == "waiting_2fa" else "code"
        if action == "two_fa":
            value = str(two_fa or "").strip()
            if not value or len(value) > 256 or re.search(r"[\x00-\x1f\x7f]", value):
                raise ValueError("2FA 密码格式无效")
            payload = {"two_fa": value}
        else:
            value = re.sub(r"\s+", "", str(code or ""))
            api_two_fa = None
            if not value:
                api_url = challenge.get("code_api_url")
                if not api_url:
                    raise ValueError("请输入验证码或配置验证码 API 地址")
                value, api_two_fa = _fetch_login_credentials(api_url)
            if not re.fullmatch(r"\d{4,8}", value):
                raise ValueError("验证码格式无效")
            payload = {"code": value, "api_two_fa": api_two_fa}
        challenge["action"] = action
        challenge["payload"] = payload
        challenge["event"].set()
    return {"status": "processing", "source": "api" if not code and action == "code" else "manual"}


def _cancel_phone_login(actor, job_id):
    event = None
    with LOGIN_CHALLENGES_LOCK:
        challenge = LOGIN_CHALLENGES.get(str(job_id))
        if challenge and challenge.get("actor") == str(actor):
            event = challenge.get("event")
            LOGIN_CHALLENGES.pop(str(job_id), None)
    if event:
        event.set()


def _run_phone_batch_item(actor, phone, code_api_url, artifact_dir, timeout=None, two_fa=None):
    timeout = int(timeout or PHONE_BATCH_ITEM_TIMEOUT_SECONDS)
    if two_fa is None:
        child_job_id = start_phone_login(actor, phone, code_api_url)
    else:
        child_job_id = start_phone_login(actor, phone, code_api_url, two_fa=two_fa)
    deadline = time.time() + timeout
    last_submit_at = 0.0
    try:
        while time.time() < deadline:
            child = job_for_actor(child_job_id, actor)
            if not child:
                return False, "手机号登录任务已过期", {}
            status = child.get("status")
            if status == "waiting_code":
                now = time.time()
                if now - last_submit_at >= PHONE_BATCH_POLL_SECONDS:
                    try:
                        submit_phone_login(actor, child_job_id)
                        last_submit_at = now
                    except ValueError:
                        pass
            elif status == "waiting_2fa":
                return False, "API 2FA 未通过，请使用单账号登录手动输入", {}
            elif status == "complete":
                artifact = artifact_for_actor(child_job_id, actor)
                if not artifact:
                    return False, "Session/JSON 产物不存在", {}
                try:
                    with zipfile.ZipFile(artifact["path"], "r") as archive:
                        _safe_extract(archive, artifact_dir)
                except (OSError, zipfile.BadZipFile, ValueError):
                    return False, "Session/JSON 产物读取失败", {}
                result_items = (child.get("result") or {}).get("results") or []
                created = next((item for item in result_items if item.get("ok")), {})
                return True, "已保存到账号库", {"account_id": created.get("account_id")}
            elif status == "failed":
                message = child.get("error") or (child.get("result") or {}).get("message")
                return False, str(message or "手机号登录失败")[:300], {}
            time.sleep(1)
        return False, "等待验证码 API 超时", {}
    finally:
        _cancel_phone_login(actor, child_job_id)


def _run_phone_batch_job(job_id, actor, entries):
    artifact = None
    try:
        with tempfile.TemporaryDirectory(prefix="gafbot-phone-batch-") as tmp:
            artifact_dir = Path(tmp) / "artifacts"
            artifact_dir.mkdir()
            for index, entry in enumerate(entries):
                phone = entry["phone"]
                _update_job(
                    job_id,
                    progress={"completed": index, "total": len(entries), "current": phone},
                )
                try:
                    item_args = (actor, phone, entry["code_api_url"], artifact_dir)
                    if entry.get("two_fa"):
                        ok, message, detail = _run_phone_batch_item(
                            *item_args,
                            two_fa=entry["two_fa"],
                        )
                    else:
                        ok, message, detail = _run_phone_batch_item(*item_args)
                    item = {
                        "label": phone,
                        "account_id": detail.get("account_id") or phone,
                        "ok": bool(ok),
                        "message": str(message)[:300],
                    }
                except Exception as exc:
                    item = {
                        "label": phone,
                        "account_id": phone,
                        "ok": False,
                        "message": f"手机号登录失败：{type(exc).__name__}",
                    }
                _append_result(job_id, item)
                store.audit(
                    actor,
                    "panel.login.batch.item",
                    item["account_id"] if item["ok"] else "phone_to_session_batch",
                    {"ok": item["ok"]},
                )
            if any(artifact_dir.iterdir()):
                zip_path = Path(tmp) / "phone-session-json.zip"
                _zip_tree(artifact_dir, zip_path)
                artifact = _artifact_from_file(
                    zip_path,
                    f"phone_session_json_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip",
                )
        with JOBS_LOCK:
            result = dict((JOBS.get(job_id) or {}).get("result") or {})
        succeeded = int(result.get("succeeded") or 0)
        failed = int(result.get("failed") or 0)
        values = {"status": "complete" if succeeded else "failed"}
        if artifact:
            values["artifact"] = artifact
        if not succeeded:
            values["error"] = "批量手机号登录未生成可用账号"
        _update_job(job_id, **values)
        store.audit(
            actor,
            "panel.login.batch.complete",
            "phone_to_session_batch",
            {"total": len(entries), "succeeded": succeeded, "failed": failed},
        )
    except Exception as exc:
        _update_job(job_id, status="failed", error=f"批量手机号登录失败：{type(exc).__name__}")
        store.audit(
            actor,
            "panel.login.batch.complete",
            "phone_to_session_batch",
            {"ok": False, "error": type(exc).__name__},
        )


def start_phone_batch_login(actor, value):
    entries = parse_phone_login_batch(value)
    with JOBS_LOCK:
        active = sum(
            1
            for job in JOBS.values()
            if job.get("actor") == str(actor)
            and job.get("kind") == "account_login_batch"
            and job.get("status") not in {"complete", "failed"}
        )
    if active:
        raise ValueError("已有批量手机号登录任务正在运行")
    job_id = _new_job(actor, "account_login_batch", "phone_to_session_batch", len(entries))
    threading.Thread(
        target=_run_phone_batch_job,
        args=(job_id, str(actor), entries),
        daemon=True,
        name=f"panel-phone-batch-{job_id[:6]}",
    ).start()
    store.audit(
        actor,
        "panel.login.batch.start",
        "phone_to_session_batch",
        {"count": len(entries)},
    )
    return job_id


def start_broadcast_job(actor, audience, message):
    if audience not in {"all", "vip", "free"}:
        raise ValueError("广播受众无效")
    if not isinstance(message, str) or not message.strip() or len(message) > 4096:
        raise ValueError("广播内容需为 1 到 4096 个字符")
    users = store.load_users()
    recipients = [
        str(user_id)
        for user_id, user in users.items()
        if str(user_id).isdigit() and (audience == "all" or user.get("status") == audience)
    ]
    job_id = _new_job(actor, "broadcast", "broadcast", len(recipients))
    threading.Thread(
        target=_run_broadcast_job,
        args=(job_id, str(actor), audience, message.strip(), recipients),
        daemon=True,
        name=f"panel-broadcast-{job_id[:6]}",
    ).start()
    store.audit(
        actor,
        "panel.broadcast.start",
        audience,
        {"recipients": len(recipients), "message_length": len(message.strip())},
    )
    return job_id


def _api_credentials(config):
    return (
        int(config.get("app_id") or os.getenv("TELEGRAM_APP_ID")),
        str(config.get("app_hash") or os.getenv("TELEGRAM_APP_HASH")),
    )


async def _clean_account_data_session(session_path, config, progress=None):
    from opentele.api import API
    from opentele.tl import TelegramClient
    from account_cleanup import clean_account_data

    api_id, api_hash = _api_credentials(config)
    official_api = API.TelegramDesktop.Generate()
    official_api.api_id = api_id
    official_api.api_hash = api_hash
    for key in ("device_model", "app_version", "system_lang_code", "system_version", "lang_pack"):
        if config.get(key):
            setattr(official_api, key, config[key])
    candidates = _login_proxy_candidates()
    for index, proxy in enumerate(candidates):
        client = TelegramClient(
            session_path, api=official_api, proxy=proxy, receive_updates=False,
            timeout=10, connection_retries=1, request_retries=0, flood_sleep_threshold=0,
        )
        try:
            try:
                await asyncio.wait_for(client.connect(), timeout=15)
                authorized = await asyncio.wait_for(client.is_user_authorized(), timeout=10)
            except Exception as exc:
                if not _is_login_connection_error(exc):
                    raise
                if index + 1 == len(candidates):
                    return False, f"连接 Telegram 失败，已尝试 {len(candidates)} 条连接路径，未执行清理", {}
                continue
            if not authorized:
                return False, "Session 无效，未执行清理", {}
            result = await clean_account_data(client, progress=progress)
            message = (
                f"退出频道 {result['channels_left']}，退出群组 {result['groups_left']}，"
                f"清除聊天 {result['chats_deleted']}，删除联系人 {result['contacts_deleted']}"
            )
            if result["errors"]:
                message += f"；异常 {len(result['errors'])} 项"
            return not result["errors"], message, result
        finally:
            try:
                await asyncio.wait_for(client.disconnect(), timeout=10)
            except Exception:
                pass


async def _clean_account(session_path, config, clean_type, progress=None):
    if clean_type == "account_data":
        return await _clean_account_data_session(session_path, config, progress=progress)
    import qingli

    if clean_type not in {"chats", "contacts", "passkeys", "all"}:
        return False, "清理类型无效", {}
    api_id, api_hash = _api_credentials(config)
    official_api = qingli.API.TelegramDesktop.Generate()
    official_api.api_id = api_id
    official_api.api_hash = api_hash
    for source, target in (
        ("device_model", "device_model"),
        ("app_version", "app_version"),
        ("system_lang_code", "system_lang_code"),
        ("system_version", "system_version"),
        ("lang_pack", "lang_pack"),
    ):
        if config.get(source):
            setattr(official_api, target, config[source])
    proxy = qingli.get_random_proxy()
    client = qingli.TelegramClient(
        session_path,
        api=official_api,
        proxy=qingli.create_proxy_dict(proxy) if proxy else None,
        receive_updates=False,
        timeout=10,
        connection_retries=1,
    )
    try:
        await asyncio.wait_for(client.connect(), timeout=15)
        if not await asyncio.wait_for(client.is_user_authorized(), timeout=10):
            return False, "session 无效", {}
        result = await qingli.clean_account_operations(client, clean_type)
        succeeded = not result.get("errors")
        message = (
            f"对话 {result.get('chats_deleted', 0)}，联系人 {result.get('contacts_deleted', 0)}，"
            f"Passkey {result.get('passkeys_deleted', 0)}"
        )
        if result.get("errors"):
            message += f"，错误 {len(result['errors'])}"
        return succeeded, message, result
    finally:
        await client.disconnect()


async def _join_account_group(session_path, config, target):
    from opentele.api import API
    from opentele.tl import TelegramClient
    from account_join import join_group, outcome

    api_id, api_hash = _api_credentials(config)
    official_api = API.TelegramDesktop.Generate()
    official_api.api_id, official_api.api_hash = api_id, api_hash
    for key in ("device_model", "app_version", "system_lang_code", "system_version", "lang_pack"):
        if config.get(key):
            setattr(official_api, key, config[key])
    candidates = _login_proxy_candidates()
    for index, proxy in enumerate(candidates):
        client = TelegramClient(
            session_path, api=official_api, proxy=proxy, receive_updates=False,
            timeout=10, connection_retries=1, request_retries=0, flood_sleep_threshold=0,
            auto_reconnect=False,
        )
        try:
            try:
                await asyncio.wait_for(client.connect(), 15)
                authorized = await asyncio.wait_for(client.is_user_authorized(), 10)
            except Exception as exc:
                if not _is_login_connection_error(exc):
                    return outcome("failed", f"会话校验失败（{type(exc).__name__}），未执行入群")
                if index + 1 == len(candidates):
                    return outcome("connection_failed", f"连接 Telegram 失败，已尝试 {len(candidates)} 条路径，未执行入群")
                continue
            if not authorized:
                return outcome("session_invalid", "Session 无效，未执行入群")
            # Connection fallback ends before the first join request; never replay it.
            return await join_group(client, target)
        finally:
            try:
                await asyncio.wait_for(client.disconnect(), 10)
            except Exception:
                pass


async def _run_account_tool(tool, account_id, options, artifact_dir, progress=None):
    if tool == "join_group":
        from feature_controls import require_features
        require_features(store, "join_group")
    with store.materialize_account(account_id) as (row, session_path, json_path):
        if tool == "export_material":
            stem = _safe_account_stem(account_id)
            shutil.copy2(session_path, artifact_dir / f"{stem}.session")
            shutil.copy2(json_path, artifact_dir / f"{stem}.json")
            return True, "最新 Session 已加入导出包", {}
        config = row["config"]
        if tool == "join_group":
            return await _join_account_group(session_path, config, options["target"])
        api_id, api_hash = _api_credentials(config)
        if tool == "bidirectional":
            from shuangxiang import process_session

            result = await process_session(session_path, json_path, api_id, api_hash)
            ok = result.get("status") in {"unlimited", "limited", "unknown"}
            return ok, result.get("message") or "双向测试完成", result
        if tool == "privacy":
            from yinsi import check_session_privacy

            settings = options.get("privacy") or {}
            allowed_keys = {"phone", "last_seen", "forward", "profile_photo"}
            allowed_values = {"everyone", "contacts", "nobody"}
            if not settings or any(key not in allowed_keys or value not in allowed_values for key, value in settings.items()):
                return False, "隐私配置参数无效", {}
            result = await check_session_privacy(
                session_path, json_path, api_id, api_hash, settings
            )
            return result.get("status") == "success", result.get("message") or "隐私配置完成", result
        if tool == "material":
            from shailiao import check_material_capability

            result = await check_material_capability(session_path, json_path, api_id, api_hash)
            return result.get("status") == "success", result.get("message") or "筛料检查完成", result
        if tool == "clean":
            return await _clean_account(session_path, config, str(options.get("clean_type") or "all"), progress=progress)
        if tool == "destroy":
            from xiaohui import destroy_session

            ok, message, phone = await destroy_session(session_path, json_path, api_id, api_hash)
            store.update_account_status(
                account_id,
                "dead" if ok else "warning",
                message,
                options.get("actor"),
                "account.destroy_session",
            )
            return ok, message, {"phone": phone}
        if tool == "passkey_create":
            from passkey import create_single_passkey

            ok, message = await create_single_passkey(
                session_path, json_path, artifact_dir, api_id, api_hash
            )
            return ok, message, {}
    return False, "不支持的账号工具", {}


def _artifact_from_file(source, filename, mimetype="application/zip"):
    suffix = Path(filename).suffix or ".bin"
    with tempfile.NamedTemporaryFile(prefix="gafbot-panel-result-", suffix=suffix, delete=False) as handle:
        artifact_path = handle.name
    shutil.copyfile(source, artifact_path)
    return {"path": artifact_path, "filename": filename, "mimetype": mimetype}


def _zip_tree(root, output_path):
    root = Path(root)
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(root.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(root).as_posix())


def _safe_account_stem(account_id):
    stem = re.sub(r"[^0-9A-Za-z_.-]", "_", str(account_id)).strip(".")
    if not stem:
        raise ValueError("账号 ID 无效")
    return stem


def _run_account_job(job_id, actor, tool, account_ids, options):
    options["actor"] = actor
    artifact = None
    try:
        with tempfile.TemporaryDirectory(prefix="gafbot-account-tool-") as tmp:
            artifact_dir = Path(tmp) / "artifacts"
            artifact_dir.mkdir()
            for index, account_id in enumerate(account_ids):
                if tool == "join_group" and index:
                    time.sleep(options.get("interval_seconds", 3))
                try:
                    if tool == "clean":
                        def report_cleanup(summary):
                            with JOBS_LOCK:
                                job = JOBS.get(job_id)
                                if job:
                                    job["progress"]["cleanup"] = dict(summary, account_id=account_id)
                        operation = _run_account_tool(tool, account_id, options, artifact_dir, progress=report_cleanup)
                    else:
                        operation = _run_account_tool(tool, account_id, options, artifact_dir)
                    ok, message, detail = asyncio.run(operation)
                    safe_detail = {
                        key: value
                        for key, value in (detail or {}).items()
                        if key not in {"json_path", "json_file", "new_session_path", "new_json_path", "tdata_dir"}
                    }
                    item = {
                        "account_id": account_id,
                        "label": account_id,
                        "ok": bool(ok),
                        "message": str(message)[:300],
                        "detail": safe_detail,
                    }
                except Exception as exc:
                    item = {
                        "account_id": account_id,
                        "label": account_id,
                        "ok": False,
                        "message": f"处理失败：{type(exc).__name__}",
                    }
                _append_result(job_id, item)
                store.audit(actor, "panel.tool.account", account_id, {"tool": tool, "ok": item["ok"]})
            if tool in {"passkey_create", "export_material"} and any(artifact_dir.iterdir()):
                prefix = "passkeys" if tool == "passkey_create" else "latest_sessions"
                zip_path = Path(tmp) / f"{prefix}.zip"
                _zip_tree(artifact_dir, zip_path)
                artifact = _artifact_from_file(
                    zip_path,
                    f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip",
                )
        values = {"status": "complete"}
        if artifact:
            values["artifact"] = artifact
        _update_job(job_id, **values)
    except Exception as exc:
        _update_job(job_id, status="failed", error=f"任务失败：{type(exc).__name__}")
    finally:
        if tool == "join_group":
            with JOBS_LOCK:
                ACTIVE_JOIN_ACCOUNTS.difference_update(account_ids)
        if tool == "clean":
            with JOBS_LOCK:
                ACTIVE_CLEANUP_ACCOUNTS.difference_update(account_ids)


def _extract_zip(zip_path, target):
    try:
        with zipfile.ZipFile(zip_path, "r") as archive:
            _safe_extract(archive, target)
    except zipfile.BadZipFile as exc:
        raise ValueError("上传的文件不是有效 ZIP") from exc


def _paired_sessions(root):
    root = Path(root)
    pairs = []
    for session_path in sorted(root.rglob("*.session")):
        json_path = session_path.with_suffix(".json")
        pairs.append((session_path, json_path if json_path.is_file() else None))
    return pairs


def _two_fa_for_pair(json_path, fallback_dir):
    if json_path:
        try:
            data = json.loads(Path(json_path).read_text(encoding="utf-8"))
            for key in ("two_fa", "twofa", "2fa", "password"):
                if data.get(key):
                    return str(data[key]).strip()
        except (OSError, UnicodeError, json.JSONDecodeError):
            pass
    from huzhuan import read_2fa_from_folder

    return read_2fa_from_folder(str(fallback_dir))


def _account_library_upload(account_ids, tmp):
    source = Path(tmp) / "account-library"
    source.mkdir()
    for account_id in account_ids:
        with store.materialize_account(account_id) as (_row, session_path, json_path):
            stem = _safe_account_stem(account_id)
            shutil.copy2(session_path, source / f"{stem}.session")
            shutil.copy2(json_path, source / f"{stem}.json")
    archive_path = Path(tmp) / "account-library.zip"
    _zip_tree(source, archive_path)
    return {"path": str(archive_path), "name": archive_path.name}


def _merge_files(uploads, tmp):
    merged = {}
    for index, upload in enumerate(uploads):
        extract_dir = Path(tmp) / f"source-{index}"
        extract_dir.mkdir(parents=True)
        _extract_zip(upload["path"], extract_dir)
        for session_path, json_path in _paired_sessions(extract_dir):
            merged[session_path.stem] = (session_path, json_path)
    if not merged:
        raise ValueError("ZIP 内未找到 session")
    output = Path(tmp) / "merged"
    output.mkdir()
    for stem, (session_path, json_path) in merged.items():
        shutil.copy2(session_path, output / f"{stem}.session")
        if json_path:
            shutil.copy2(json_path, output / f"{stem}.json")
    archive_path = Path(tmp) / "merged.zip"
    _zip_tree(output, archive_path)
    return archive_path, len(merged), f"已整合 {len(merged)} 个账号"


def _unpack_file(upload, options, tmp):
    extract_dir = Path(tmp) / "source"
    extract_dir.mkdir()
    _extract_zip(upload["path"], extract_dir)
    pairs = _paired_sessions(extract_dir)
    if not pairs:
        raise ValueError("ZIP 内未找到 session")
    format_value = str(options.get("format") or "-10-").strip()
    fixed = re.fullmatch(r"-(\d+)-", format_value)
    if fixed:
        size = int(fixed.group(1))
        if size < 1 or size > 1000:
            raise ValueError("每包数量需为 1 到 1000")
        sizes = [size] * (len(pairs) // size)
        if len(pairs) % size:
            sizes.append(len(pairs) % size)
    else:
        try:
            sizes = [int(value.strip()) for value in format_value.split(",")]
        except ValueError as exc:
            raise ValueError("拆包格式应为 -10- 或 5,5,5") from exc
        if not sizes or any(value < 1 or value > 1000 for value in sizes) or sum(sizes) > len(pairs):
            raise ValueError("拆包数量无效")
        if sum(sizes) < len(pairs):
            sizes.append(len(pairs) - sum(sizes))
    bundle = Path(tmp) / "bundle"
    bundle.mkdir()
    offset = 0
    for index, size in enumerate(sizes, 1):
        pack_dir = Path(tmp) / f"pack-{index}"
        pack_dir.mkdir()
        for session_path, json_path in pairs[offset : offset + size]:
            shutil.copy2(session_path, pack_dir / session_path.name)
            if json_path:
                shutil.copy2(json_path, pack_dir / json_path.name)
        pack_zip = bundle / f"pack_{index:02d}.zip"
        _zip_tree(pack_dir, pack_zip)
        offset += size
    archive_path = Path(tmp) / "unpacked.zip"
    _zip_tree(bundle, archive_path)
    return archive_path, len(pairs), f"已拆分 {len(pairs)} 个账号，共 {len(sizes)} 包"


def _find_tdata(root):
    return sorted(path for path in Path(root).rglob("tdata") if path.is_dir())


async def _convert_file(upload, direction, tmp):
    from huzhuan import convert_session_to_tdata, convert_tdata_to_session, read_2fa_from_folder

    extract_dir = Path(tmp) / "source"
    extract_dir.mkdir()
    _extract_zip(upload["path"], extract_dir)
    output = Path(tmp) / "converted"
    output.mkdir()
    results = []
    if direction == "session_to_tdata":
        sources = _paired_sessions(extract_dir)
        for session_path, json_path in sources:
            ok, message, _path = await convert_session_to_tdata(
                str(session_path), str(output), _two_fa_for_pair(json_path, session_path.parent)
            )
            results.append((ok, str(message)))
    else:
        sources = _find_tdata(extract_dir)
        for index, tdata_dir in enumerate(sources, 1):
            account_dir = output / f"account-{index}"
            account_dir.mkdir()
            ok, message, _path = await convert_tdata_to_session(
                str(tdata_dir), str(account_dir), read_2fa_from_folder(str(tdata_dir.parent))
            )
            results.append((ok, str(message)))
    if not results:
        raise ValueError("ZIP 内未找到可转换的账号")
    archive_path = Path(tmp) / "converted.zip"
    _zip_tree(output, archive_path)
    succeeded = sum(1 for ok, _message in results if ok)
    return archive_path, len(results), f"转换完成：成功 {succeeded}，失败 {len(results) - succeeded}"


async def _check_ban(options, tmp):
    from telethon import TelegramClient
    from telethon.errors import FloodWaitError
    from shaiban import create_proxy_dict, get_random_proxy

    raw = str(options.get("phones") or "")
    phones = []
    for value in re.split(r"[\s,;]+", raw):
        digits = re.sub(r"\D", "", value)
        if digits:
            phones.append(f"+{digits}")
    phones = list(dict.fromkeys(phones))[:100]
    if not phones:
        raise ValueError("请输入有效手机号")
    api_id = int(os.getenv("TELEGRAM_APP_ID"))
    api_hash = os.getenv("TELEGRAM_APP_HASH")
    banned, available, uncertain = [], [], []
    for index, phone in enumerate(phones):
        client = TelegramClient(
            str(Path(tmp) / f"ban-check-{index}"),
            api_id,
            api_hash,
            proxy=(lambda proxy: create_proxy_dict(proxy) if proxy else None)(get_random_proxy()),
        )
        try:
            await asyncio.wait_for(client.connect(), timeout=15)
            try:
                await asyncio.wait_for(client.send_code_request(phone), timeout=20)
                available.append(phone)
            except FloodWaitError:
                uncertain.append(phone)
            except Exception as exc:
                value = str(exc).lower()
                if "phone_number_invalid" in value or "phone_number_banned" in value:
                    banned.append(phone)
                else:
                    uncertain.append(phone)
        except Exception:
            uncertain.append(phone)
        finally:
            await client.disconnect()
        await asyncio.sleep(0.2)
    output = Path(tmp) / "ban-result"
    output.mkdir()
    (output / "banned.txt").write_text("\n".join(banned), encoding="utf-8")
    (output / "available.txt").write_text("\n".join(available), encoding="utf-8")
    (output / "uncertain.txt").write_text("\n".join(uncertain), encoding="utf-8")
    archive_path = Path(tmp) / "ban-result.zip"
    _zip_tree(output, archive_path)
    return archive_path, len(phones), f"检测完成：封禁 {len(banned)}，正常 {len(available)}，待复查 {len(uncertain)}"


async def _passkey_login(upload, tmp):
    from passkey import login_single_passkey

    source = Path(tmp) / "passkeys"
    source.mkdir()
    upload_path = Path(upload["path"])
    if upload_path.suffix.lower() == ".zip":
        _extract_zip(upload_path, source)
    else:
        shutil.copy2(upload_path, source / upload["name"])
    passkeys = sorted(path for path in source.rglob("*") if path.is_file() and path.suffix.lower() == ".passkey")
    if not passkeys:
        raise ValueError("未找到 Passkey 文件")
    output = Path(tmp) / "sessions"
    output.mkdir()
    api_id = int(os.getenv("TELEGRAM_APP_ID"))
    api_hash = os.getenv("TELEGRAM_APP_HASH")
    results = [await login_single_passkey(path, output, api_id, api_hash) for path in passkeys]
    archive_path = Path(tmp) / "passkey-login.zip"
    _zip_tree(output, archive_path)
    succeeded = sum(1 for ok, _message in results if ok)
    return archive_path, len(results), f"Passkey 登录完成：成功 {succeeded}，失败 {len(results) - succeeded}"


async def _regtime(upload, tmp):
    import aiohttp
    import shaireg

    extract_dir = Path(tmp) / "source"
    extract_dir.mkdir()
    _extract_zip(upload["path"], extract_dir)
    accounts = []
    for json_path in sorted(extract_dir.rglob("*.json")):
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
            user_id = data.get("user_id")
            phone = str(data.get("phone") or json_path.stem)
            session_path = json_path.with_suffix(".session")
            dc_id = shaireg.get_dc_id_from_session(str(session_path)) if session_path.is_file() else data.get("dc_id")
            if user_id and dc_id:
                accounts.append((phone, str(user_id), str(dc_id), json_path, session_path if session_path.is_file() else None))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
    if not accounts:
        raise ValueError("没有可查询注册时间的账号")
    connector = aiohttp.TCPConnector(ssl=False)
    async with aiohttp.ClientSession(connector=connector) as session:
        dates = await asyncio.gather(
            *(shaireg.fetch_regtime(session, user_id, dc_id) for _phone, user_id, dc_id, _json, _session in accounts),
            return_exceptions=True,
        )
    output = Path(tmp) / "regtime"
    output.mkdir()
    success = 0
    for account, value in zip(accounts, dates):
        phone, _user_id, _dc_id, json_path, session_path = account
        date_value = str(value) if value and not isinstance(value, Exception) else "unknown"
        if date_value != "unknown":
            success += 1
        account_dir = output / re.sub(r"[^0-9A-Za-z_.-]", "_", date_value) / re.sub(r"[^0-9A-Za-z_.-]", "_", phone)
        account_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(json_path, account_dir / json_path.name)
        if session_path:
            shutil.copy2(session_path, account_dir / session_path.name)
    archive_path = Path(tmp) / "regtime.zip"
    _zip_tree(output, archive_path)
    return archive_path, len(accounts), f"注册时间查询完成：成功 {success}，待复查 {len(accounts) - success}"


def _run_file_job(job_id, actor, tool, uploads, options, source="upload", account_ids=None):
    artifact = None
    try:
        with tempfile.TemporaryDirectory(prefix="gafbot-file-tool-") as tmp:
            effective_uploads = uploads
            if source == "account_library":
                effective_uploads = [_account_library_upload(account_ids or [], tmp)]
            if tool == "merge":
                output, count, message = _merge_files(effective_uploads, tmp)
            elif tool == "unpack":
                output, count, message = _unpack_file(effective_uploads[0], options, tmp)
            elif tool in {"session_to_tdata", "tdata_to_session"}:
                output, count, message = asyncio.run(_convert_file(effective_uploads[0], tool, tmp))
            elif tool == "check_ban":
                output, count, message = asyncio.run(_check_ban(options, tmp))
            elif tool == "passkey_login":
                output, count, message = asyncio.run(_passkey_login(effective_uploads[0], tmp))
            elif tool == "regtime":
                output, count, message = asyncio.run(_regtime(effective_uploads[0], tmp))
            else:
                raise ValueError("不支持的文件工具")
            filename = f"{tool}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
            artifact = _artifact_from_file(output, filename)
            with JOBS_LOCK:
                if job_id in JOBS:
                    JOBS[job_id]["result"] = {
                        "total": count,
                        "succeeded": count,
                        "failed": 0,
                        "results": [{"label": tool, "ok": True, "message": message}],
                    }
                    JOBS[job_id]["progress"] = {"completed": count, "total": count}
        _update_job(job_id, status="complete", artifact=artifact)
        store.audit(actor, "panel.tool.complete", tool, {"ok": True, "count": count})
    except Exception as exc:
        _append_result(job_id, {"label": tool, "ok": False, "message": str(exc)[:300]})
        _update_job(job_id, status="failed", error=str(exc)[:300] or type(exc).__name__)
        store.audit(actor, "panel.tool.complete", tool, {"ok": False, "error": type(exc).__name__})
    finally:
        for upload in uploads:
            _remove_file(upload.get("path"))


def _run_broadcast_job(job_id, actor, audience, message, recipients):
    token = os.getenv("BOT_TOKEN")
    if not token:
        _update_job(job_id, status="failed", error="Bot Token 未配置")
        return
    endpoint = f"https://api.telegram.org/bot{token}/sendMessage"
    for user_id in recipients:
        try:
            response = requests.post(
                endpoint,
                json={"chat_id": user_id, "text": message},
                timeout=20,
            )
            ok = response.ok and bool((response.json() or {}).get("ok"))
            if ok:
                item = {"label": user_id, "ok": True, "message": "已发送"}
            else:
                item = {"label": user_id, "ok": False, "message": "发送失败"}
        except (requests.RequestException, ValueError):
            item = {"label": user_id, "ok": False, "message": "发送失败"}
        _append_result(job_id, item)
        time.sleep(0.06)
    _update_job(job_id, status="complete")
    job = job_for_actor(job_id, actor) or {}
    result = job.get("result") or {}
    store.audit(
        actor,
        "panel.broadcast.complete",
        audience,
        {"succeeded": result.get("succeeded", 0), "failed": result.get("failed", 0)},
    )

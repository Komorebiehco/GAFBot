import asyncio
import json
import os
import re
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path

from supabase_store import store


MAX_ARCHIVE_MEMBERS = 5000
MAX_EXTRACTED_SIZE = 200 * 1024 * 1024


def _safe_extract(archive, target_dir):
    members = archive.infolist()
    if len(members) > MAX_ARCHIVE_MEMBERS:
        raise ValueError("ZIP 内文件数量过多")
    if sum(member.file_size for member in members) > MAX_EXTRACTED_SIZE:
        raise ValueError("ZIP 解压后超过 200 MB")

    root = Path(target_dir).resolve()
    for member in members:
        relative = member.filename.replace("\\", "/")
        parts = [part for part in relative.split("/") if part not in ("", ".")]
        if (
            relative.startswith("/")
            or re.match(r"^[A-Za-z]:", relative)
            or ".." in parts
            or stat.S_IFMT(member.external_attr >> 16) == stat.S_IFLNK
        ):
            raise ValueError("ZIP 包含非法路径")
        destination = root.joinpath(*parts).resolve()
        if destination != root and root not in destination.parents:
            raise ValueError("ZIP 包含越界路径")
        if member.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(member) as source, destination.open("wb") as output:
            shutil.copyfileobj(source, output)


def _load_json(path):
    if not path:
        return {}
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}


def _optional_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "y", "premium", "vip"}:
            return True
        if normalized in {"0", "false", "no", "n", "free", "none"}:
            return False
    return None


def _account_config(name, json_path, mode, manual_two_fa):
    from zhuanapi import clean_phone, sanitize_2fa

    config = _load_json(json_path)
    try:
        app_id = int(config.get("app_id") or os.getenv("TELEGRAM_APP_ID"))
    except (TypeError, ValueError):
        app_id = int(os.getenv("TELEGRAM_APP_ID"))
    app_hash = config.get("app_hash") or os.getenv("TELEGRAM_APP_HASH")
    phone = next(
        (
            str(config.get(field))
            for field in ("phone", "number", "phone_number", "Phone", "账号", "电话号码", "手机号")
            if config.get(field)
        ),
        str(name),
    )
    two_fa = ""
    if mode == "manual":
        two_fa = manual_two_fa or ""
    elif mode == "from_json":
        value = next(
            (
                config.get(field)
                for field in ("2fa", "2FA", "two_fa", "password", "twofa")
                if config.get(field)
            ),
            "",
        )
        two_fa = sanitize_2fa(str(value)) if value else ""
    result = {
        "phone": clean_phone(phone),
        "two_fa": two_fa,
        "app_id": app_id,
        "app_hash": app_hash,
        "device_model": config.get("device_model"),
        "app_version": config.get("app_version"),
        "system_lang_code": config.get("system_lang_code"),
        "system_version": config.get("system_version") or config.get("sdk") or config.get("SDK"),
        "system_vision": config.get("system_version") or config.get("sdk") or config.get("SDK"),
        "lang_pack": config.get("lang_pack"),
    }
    premium = _optional_bool(config.get("premium", config.get("is_premium")))
    if premium is not None:
        result["premium"] = premium
    return result


async def import_account_archive(zip_path, actor, mode="from_json", manual_two_fa=None):
    from zhuanapi import (
        convert_tdata_to_session_with_proxy,
        create_proxy_dict,
        find_tdata_folders,
        get_random_proxy,
        read_2fa_from_folder,
        sanitize_2fa,
    )

    if mode not in {"from_json", "no_2fa", "manual"}:
        raise ValueError("无效的 2FA 处理方式")
    if mode == "manual":
        manual_two_fa = sanitize_2fa(str(manual_two_fa or ""))

    with tempfile.TemporaryDirectory(prefix="gafbot-web-import-") as tmp:
        extract_dir = Path(tmp) / "extracted"
        extract_dir.mkdir()
        try:
            with zipfile.ZipFile(zip_path, "r") as archive:
                _safe_extract(archive, extract_dir)
        except zipfile.BadZipFile as exc:
            raise ValueError("上传的文件不是有效 ZIP") from exc

        session_files = sorted(extract_dir.rglob("*.session"))
        json_files = {
            path.stem: path
            for path in sorted(extract_dir.rglob("*.json"))
        }
        tdata_dirs = sorted(find_tdata_folders(str(extract_dir)))
        source_count = len(session_files) if session_files else len(tdata_dirs)
        if source_count == 0:
            raise ValueError("ZIP 内未找到 session 或 tdata")

        store.operation_start("convert_api", source_count)
        accounts = []
        results = []
        if session_files:
            for session_path in session_files:
                accounts.append(
                    (session_path.stem, str(session_path), str(json_files.get(session_path.stem) or ""))
                )
        else:
            converted_dir = Path(tmp) / "converted"
            converted_dir.mkdir()
            for index, tdata_dir in enumerate(tdata_dirs, 1):
                parent = os.path.dirname(tdata_dir)
                two_fa = (
                    manual_two_fa
                    if mode == "manual"
                    else read_2fa_from_folder(parent) if mode == "from_json" else None
                )
                proxy = get_random_proxy()
                output_dir = converted_dir / f"account-{index}"
                output_dir.mkdir()
                success, phone, session_path, json_path, error = await convert_tdata_to_session_with_proxy(
                    tdata_dir,
                    str(output_dir),
                    two_fa,
                    create_proxy_dict(proxy) if proxy else None,
                )
                if success and session_path:
                    accounts.append((phone, session_path, json_path or ""))
                else:
                    store.operation_complete("convert_api", False)
                    results.append(
                        {"source": Path(parent).name, "ok": False, "message": str(error or "tdata 转换失败")[:160]}
                    )
                await asyncio.sleep(0.2)

        for name, session_path, json_path in accounts:
            try:
                config = _account_config(name, json_path, mode, manual_two_fa)
                created = store.create_account(session_path, config, actor)
                store.operation_complete("convert_api", True)
                results.append(
                    {"source": str(name), "account_id": created["id"], "phone": config["phone"], "ok": True}
                )
            except Exception as exc:
                store.operation_complete("convert_api", False)
                results.append(
                    {"source": str(name), "ok": False, "message": f"导入失败：{type(exc).__name__}"}
                )

    succeeded = sum(1 for result in results if result["ok"])
    return {
        "total": source_count,
        "succeeded": succeeded,
        "failed": source_count - succeeded,
        "results": results,
    }

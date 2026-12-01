"""Account organization, kept separate from credentials and automation settings."""

import re
import os
import secrets
import threading
from contextlib import contextmanager
from pathlib import Path
from requests.exceptions import RequestException

from supabase_store import StoreError, iso_now

GROUPS_OBJECT = "settings/account_groups.json.enc"
_LOCK = threading.Lock()
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")


class GroupConflict(ValueError):
    pass


def group_name(value):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 40:
        raise ValueError("分组名称需为 1 到 40 个字符")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("分组名称不能包含控制字符")
    return value.strip()


@contextmanager
def group_write_lock():
    # All panel workers on this instance use the same file; no database data lives here.
    with _LOCK, Path(__file__).with_name(".account-groups.lock").open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise GroupConflict("分组正在保存，请稍后重试") from None
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise GroupConflict("分组正在保存，请稍后重试") from None
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def load_groups(store):
    store.require_configured()
    try:
        raw = store._storage_request("GET", GROUPS_OBJECT, allow_missing=True, fresh=True)
        if raw is None:
            return {"version": 1, "revision": "0", "groups": [], "assignments": {}}
        saved = store._decrypt_json(raw.decode())
        if not isinstance(saved, dict) or saved.get("version") != 1:
            raise ValueError()
        groups, assignments = saved.get("groups"), saved.get("assignments")
        if not isinstance(groups, list) or len(groups) > 100 or not isinstance(assignments, dict):
            raise ValueError()
        if not isinstance(saved.get("revision"), str) or not _ID.fullmatch(saved["revision"]):
            raise ValueError()
        ids, names = set(), set()
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("id"), str) or not _ID.fullmatch(group["id"]):
                raise ValueError()
            name = group_name(group.get("name"))
            if group["id"] in ids or name.casefold() in names:
                raise ValueError()
            ids.add(group["id"])
            names.add(name.casefold())
        if any(not isinstance(key, str) or not _ID.fullmatch(key)
               or not isinstance(value, str) or value not in ids
               for key, value in assignments.items()):
            raise ValueError()
        return saved
    except StoreError:
        raise
    except Exception:
        raise StoreError("账号分组读取失败，请刷新后重试") from None


def update_groups(store, action, body, actor):
    if not isinstance(body, dict):
        raise ValueError("分组请求格式无效")
    with group_write_lock():
        saved = load_groups(store)
        if body.get("revision") != saved["revision"]:
            raise GroupConflict("分组已被更新，请刷新后重试")
        groups, assignments = saved["groups"], saved["assignments"]
        group_id = body.get("group_id")
        target = next((item for item in groups if item["id"] == group_id), None)
        detail = {}
        if action in ("create", "rename"):
            name = group_name(body.get("name"))
            if action == "rename" and not target:
                raise ValueError("分组不存在")
            if any(item["name"].casefold() == name.casefold()
                   and (action == "create" or item["id"] != group_id) for item in groups):
                raise ValueError("已有同名分组")
            if action == "create":
                if len(groups) >= 100:
                    raise ValueError("最多创建 100 个分组")
                group_id = secrets.token_hex(8)
                groups.append({"id": group_id, "name": name})
            else:
                target["name"] = name
        elif action == "delete":
            if not target:
                raise ValueError("分组不存在")
            groups.remove(target)
            saved["assignments"] = {key: value for key, value in assignments.items() if value != group_id}
        elif action == "assign":
            if group_id != "" and not target:
                raise ValueError("分组不存在")
            account_ids = body.get("account_ids")
            if not isinstance(account_ids, list) or not 1 <= len(account_ids) <= 500:
                raise ValueError("每次请选择 1 到 500 个账号")
            if any(not isinstance(value, str) or not _ID.fullmatch(value) for value in account_ids):
                raise ValueError("账号 ID 格式无效")
            account_ids = list(dict.fromkeys(account_ids))
            found = set()
            for offset in range(0, len(account_ids), 100):
                rows = store._rest("GET", "gafbot_accounts", params={
                    "select": "id", "id": "in.(" + ",".join(account_ids[offset:offset + 100]) + ")",
                })
                found.update(row["id"] for row in rows or [])
            if found != set(account_ids):
                raise ValueError("部分账号已不存在，请刷新账号列表")
            for account_id in account_ids:
                if group_id:
                    assignments[account_id] = group_id
                else:
                    assignments.pop(account_id, None)
            detail["count"] = len(account_ids)
        else:
            raise ValueError("无效的分组操作")
        saved["revision"] = secrets.token_hex(16)
        saved["updated_at"] = iso_now()
        try:
            store._storage_request("POST", GROUPS_OBJECT, store._encrypt_json(saved).encode())
            if load_groups(store)["revision"] != saved["revision"]:
                raise StoreError("分组保存结果已变化，请刷新确认")
            store.audit(actor, f"account.group.{action}", group_id or "ungrouped", detail)
        except RequestException:
            raise StoreError("分组保存结果未确认，请刷新后核对") from None
        return saved

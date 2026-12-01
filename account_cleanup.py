"""Explicit account-data cleanup; never changes credentials or revokes peer history."""

import asyncio
import time

from telethon import functions, types
from telethon.errors import FloodWaitError


class CleanupStopped(Exception):
    pass


async def clean_account_data(client, progress=None, budget_seconds=1800):
    result = {
        "scope": "account_data",
        "channels_left": 0,
        "groups_left": 0,
        "chats_deleted": 0,
        "contacts_deleted": 0,
        "errors": [],
        "stopped": False,
        "completed": 0,
        "total": 0,
    }
    deadline = time.monotonic() + budget_seconds

    def report(stage):
        if progress:
            progress({key: value for key, value in result.items() if key != "errors"} | {"stage": stage})

    async def call(factory, timeout=30):
        # Retry only an explicit short rate-limit rejection, never an unknown write result.
        for attempt in range(2):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CleanupStopped("本次清理达到时间上限，剩余项目未执行")
            try:
                return await asyncio.wait_for(factory(), timeout=min(timeout, remaining))
            except FloodWaitError as exc:
                seconds = max(1, int(exc.seconds))
                if attempt or seconds > 15 or seconds >= remaining:
                    raise CleanupStopped(f"Telegram 限流，需等待 {seconds} 秒后再操作；剩余项目未执行") from exc
                report(f"Telegram 限流，等待 {seconds} 秒")
                await asyncio.sleep(seconds)
            except (TimeoutError, ConnectionError, OSError) as exc:
                raise CleanupStopped(f"连接中断或超时（{type(exc).__name__}），当前操作结果待核实，后续操作已停止") from exc

    def failure(label, exc):
        explanations = {
            "UserCreatorError": "账号是创建者，需要先转让所有权才能退出",
            "ChannelPrivateError": "无法访问该频道或群组",
            "ChatAdminRequiredError": "权限不足",
            "PeerIdInvalidError": "对话或联系人已不可访问",
            "AuthKeyUnregisteredError": "账号会话已失效",
            "SessionRevokedError": "账号会话已被撤销",
        }
        code = type(exc).__name__
        result["errors"].append(f"{label}：{explanations.get(code, 'Telegram 拒绝该操作')}（{code}）")

    async def erase_history(peer):
        # Telegram can return an offset when another deleteHistory request is needed.
        while True:
            response = await call(lambda: client(functions.messages.DeleteHistoryRequest(
                peer=peer, max_id=0, revoke=False, just_clear=False,
            )))
            if not getattr(response, "offset", 0):
                break

    try:
        report("读取全部聊天和联系人")
        # Snapshot before deleting so pagination cannot skip entries as the list shrinks.
        dialogs = await call(lambda: client.get_dialogs(limit=None, folder=None, ignore_migrated=False), timeout=120)
        contacts = None
        try:
            contacts = await call(lambda: client(functions.contacts.GetContactsRequest(hash=0)))
        except CleanupStopped:
            raise
        except Exception as exc:
            failure("读取联系人", exc)
        entries = list(getattr(contacts, "contacts", []) or [])
        users = {user.id: user for user in (getattr(contacts, "users", []) or [])}
        unique_dialogs = {dialog.id: dialog for dialog in dialogs}
        result["total"] = len(unique_dialogs) + len(entries)
        report("退出频道和群组，删除聊天")
        for dialog in unique_dialogs.values():
            entity = dialog.entity
            label = f"聊天 {dialog.id}"
            try:
                if isinstance(entity, (types.Channel, types.ChannelForbidden)):
                    group = bool(getattr(entity, "megagroup", False) or getattr(entity, "gigagroup", False))
                    label = f"{'群组' if group else '频道'} {dialog.id}"
                    if getattr(entity, "creator", False):
                        result["errors"].append(f"{label}：账号是创建者，需要先转让所有权才能退出；未解散该群组或频道")
                        continue
                    await call(lambda: client(functions.channels.LeaveChannelRequest(entity)))
                    result["groups_left" if group else "channels_left"] += 1
                    # Leaving a channel removes its dialog; DeleteHistory is not valid here.
                else:
                    if isinstance(entity, (types.Chat, types.ChatForbidden)):
                        label = f"群组 {dialog.id}"
                        if not getattr(entity, "deactivated", False) and not getattr(entity, "left", False):
                            await call(lambda: client(functions.messages.DeleteChatUserRequest(
                                chat_id=entity.id, user_id=types.InputUserSelf(), revoke_history=False,
                            )))
                            result["groups_left"] += 1
                    peer = await call(lambda: client.get_input_entity(entity or dialog.id))
                    await erase_history(peer)
                result["chats_deleted"] += 1
            except CleanupStopped:
                raise
            except Exception as exc:
                failure(label, exc)
                if type(exc).__name__ in {"AuthKeyUnregisteredError", "SessionRevokedError", "AuthKeyDuplicatedError", "UserDeactivatedBanError"}:
                    raise CleanupStopped("账号会话不可用，后续清理已停止") from exc
            finally:
                result["completed"] += 1
                report("退出频道和群组，删除聊天")
            await asyncio.sleep(0.2)

        for entry in entries:
            user_id = entry.user_id
            report("删除联系人")
            try:
                await call(lambda: client(functions.contacts.DeleteContactsRequest(id=[users.get(user_id, user_id)])))
                result["contacts_deleted"] += 1
            except CleanupStopped:
                raise
            except Exception as exc:
                failure(f"联系人 {user_id}", exc)
                if type(exc).__name__ in {"AuthKeyUnregisteredError", "SessionRevokedError", "AuthKeyDuplicatedError", "UserDeactivatedBanError"}:
                    raise CleanupStopped("账号会话不可用，后续清理已停止") from exc
            finally:
                result["completed"] += 1
                report("删除联系人")
            await asyncio.sleep(0.2)

        # Clear the server's saved phonebook, preventing old imported contacts from resurfacing.
        if contacts is not None:
            try:
                await call(lambda: client(functions.contacts.ResetSavedRequest()))
            except CleanupStopped:
                raise
            except Exception as exc:
                failure("清除已同步通讯录", exc)
    except CleanupStopped as exc:
        result["stopped"] = True
        result["errors"].append(str(exc))
    except Exception as exc:
        failure("读取聊天列表", exc)
    report("已停止" if result["stopped"] else "清理结束")
    return result

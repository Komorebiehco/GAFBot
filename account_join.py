"""Join one explicitly selected Telegram group without replaying mutations."""
import asyncio
import re
from urllib.parse import urlsplit

from telethon import errors, functions, types


def parse_group_target(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 512:
        raise ValueError("请输入群组用户名或 Telegram 邀请链接")
    value = value.strip()
    if re.fullmatch(r"@[A-Za-z][A-Za-z0-9_]{3,31}", value):
        return "public", value[1:]
    if value.startswith(("t.me/", "telegram.me/")):
        value = "https://" + value
    parsed = urlsplit(value)
    if (parsed.scheme not in {"http", "https"}
            or parsed.netloc.lower() not in {"t.me", "telegram.me", "www.t.me", "www.telegram.me"}
            or parsed.query or parsed.fragment):
        raise ValueError("请填写 @群用户名、t.me 群链接或邀请链接，不支持消息链接")
    path = parsed.path.rstrip("/")
    match = re.fullmatch(r"/(?:\+|joinchat/)([A-Za-z0-9_-]{8,128})", path)
    if match:
        return "invite", match[1]
    if re.fullmatch(r"/[A-Za-z][A-Za-z0-9_]{3,31}", path) and path[1:].lower() not in {
        "joinchat", "share", "proxy", "socks", "addlist", "addstickers", "login", "invoice", "boost",
    }:
        return "public", path[1:]
    raise ValueError("群链接格式无效，请使用群主页或完整邀请链接")


def outcome(status, message, **detail):
    return status in {"joined", "already_member"}, message, dict(join_status=status, **detail)


def is_group(chat):
    return isinstance(chat, types.Chat) or (
        isinstance(chat, types.Channel) and bool(chat.megagroup or chat.gigagroup)
    )


async def join_group(client, target):
    kind, value = parse_group_target(target)
    title = ""
    try:
        if kind == "invite":
            preview = await asyncio.wait_for(client(functions.messages.CheckChatInviteRequest(value)), 30)
            chat = getattr(preview, "chat", None)
            title = str(getattr(chat or preview, "title", ""))
            if getattr(preview, "subscription_pricing", None):
                return outcome("payment_required", "该邀请需要付费，未执行加入")
            valid_group = is_group(chat) if chat is not None else (
                isinstance(preview, types.ChatInvite) and not preview.broadcast
                and (not preview.channel or bool(preview.megagroup))
            )
            if not valid_group:
                return outcome("invalid_target", "目标不是群组，未执行加入")
            if isinstance(preview, types.ChatInviteAlready):
                return outcome("already_member", "已经是群成员", group_title=title)
            request = functions.messages.ImportChatInviteRequest(value)
        else:
            chat = await asyncio.wait_for(client.get_entity(value), 30)
            if not is_group(chat):
                return outcome("invalid_target", "目标不是群组，未执行加入")
            title = str(chat.title)
            try:
                membership = await asyncio.wait_for(client(functions.channels.GetParticipantRequest(chat, "me")), 30)
            except errors.UserNotParticipantError:
                pass
            else:
                participant = membership.participant
                if isinstance(participant, types.ChannelParticipantBanned):
                    if participant.banned_rights.view_messages:
                        return outcome("failed", "账号被群组封禁，未执行加入")
                    member = not participant.left
                else:
                    member = not isinstance(participant, types.ChannelParticipantLeft)
                if member:
                    return outcome("already_member", "已经是群成员", group_title=title)
            request = functions.channels.JoinChannelRequest(chat)
        await asyncio.wait_for(client(request), 30)
        return outcome("joined", "已加入群组", group_title=title)
    except errors.UserAlreadyParticipantError:
        return outcome("already_member", "已经是群成员", group_title=title)
    except errors.InviteRequestSentError:
        return outcome("pending_approval", "入群申请已提交，等待管理员审批", group_title=title)
    except errors.FloodWaitError as exc:
        return outcome("rate_limited", f"Telegram 限流，请等待 {exc.seconds} 秒后再操作",
                       error_type=type(exc).__name__, retry_after_seconds=exc.seconds)
    except (TimeoutError, ConnectionError, OSError) as exc:
        return outcome("unknown", "连接中断或超时，结果未确认；请先在 Telegram 核实，未自动重试",
                       error_type=type(exc).__name__)
    except (errors.RPCError, ValueError) as exc:
        code = type(exc).__name__
        messages = {
            "InviteHashExpiredError": "邀请链接已过期或被撤销",
            "InviteHashInvalidError": "邀请链接无效", "InviteHashEmptyError": "邀请链接缺少标识",
            "ChannelPrivateError": "群组不可访问或账号没有加入权限",
            "UserBannedInChannelError": "账号被群组封禁", "ChannelsTooMuchError": "账号加入的群组或频道已达上限",
            "UsersTooMuchError": "群组成员已满", "UsernameInvalidError": "群用户名无效",
            "UsernameNotOccupiedError": "群用户名不存在", "InviteRequestAlreadySentError": "已提交申请，等待管理员审批",
        }
        if code == "InviteRequestAlreadySentError":
            return outcome("pending_approval", messages[code], group_title=title)
        return outcome("failed", f"{messages.get(code, '无法加入群组')}（{code}）", error_type=code)

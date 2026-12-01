import asyncio
import re


BALANCE_PATTERNS = (
    (r"(?i)(\d+(?:\.\d+)?)[ \t]*USDT\b", "USDT"),
    (r"(?i)(?:USDT|U币|Tether)[^\d\r\n]{0,12}(\d+(?:\.\d+)?)", "USDT"),
    (r"(?i)(\d+(?:\.\d+)?)[ \t]*TRX\b", "TRX"),
    (r"(?i)(?:TRX|波场)[^\d\r\n]{0,12}(\d+(?:\.\d+)?)", "TRX"),
    (r"(?i)(?:CNY|人民币|￥)[^\d\r\n]{0,12}(\d+(?:\.\d+)?)", "CNY"),
    (r"(?i)余额[^\d\r\n]{0,8}(\d+(?:\.\d+)?)", "balance"),
)


def parse_okpay_balances(text):
    balances = {}
    for pattern, currency in BALANCE_PATTERNS:
        match = re.search(pattern, str(text or ""))
        if match and currency not in balances:
            balances[currency] = match.group(1)
    return balances


def balance_message(balances, bot="Okpay"):
    preferred = ("USDT", "TRX", "CNY", "balance")
    labels = {"balance": "余额"}
    values = [
        f"{labels.get(currency, currency)} {balances[currency]}"
        for currency in preferred
        if currency in balances
    ]
    if values:
        return " / ".join(values)
    return f"已收到 @{bot} 回复，未识别到余额"


async def check_okpay_balance(session_path, config, api_id, api_hash, bot="Okpay", wait=4.0):
    from telethon import TelegramClient

    from telegram_config import telegram_text

    bot = str(bot or "Okpay").lstrip("@").strip() or "Okpay"
    wait = max(2.0, min(float(wait or 4.0), 20.0))
    proxy = None
    try:
        from shaihuo import create_proxy_dict, get_random_proxy

        selected_proxy = get_random_proxy()
        proxy = create_proxy_dict(selected_proxy) if selected_proxy else None
    except Exception:
        proxy = None

    client_options = {
        "receive_updates": False,
        "timeout": 10,
        "connection_retries": 1,
    }
    metadata = {
        "device_model": config.get("device_model"),
        "system_version": config.get("system_version") or config.get("system_vision") or config.get("sdk") or config.get("SDK"),
        "app_version": config.get("app_version"),
        "system_lang_code": config.get("system_lang_code") or config.get("system_lang_pack"),
        "lang_code": config.get("lang_code") or config.get("lang_pack"),
    }
    for field, value in metadata.items():
        normalized = telegram_text(value)
        if normalized:
            client_options[field] = normalized

    client = TelegramClient(
        session_path,
        int(api_id),
        telegram_text(api_hash),
        proxy=proxy,
        **client_options,
    )
    await asyncio.wait_for(client.connect(), timeout=15)
    try:
        if not await asyncio.wait_for(client.is_user_authorized(), timeout=10):
            return {
                "status": "failed",
                "message": "Session 未授权",
                "bot": bot,
                "balances": {},
            }
        me = await asyncio.wait_for(client.get_me(), timeout=10)
        started = await asyncio.wait_for(client.send_message(bot, "/start"), timeout=12)
        await asyncio.sleep(wait)
        try:
            await asyncio.wait_for(client.send_message(bot, "余额"), timeout=12)
        except Exception:
            pass
        await asyncio.sleep(max(2.0, wait * 0.6))

        replies = []
        async for message in client.iter_messages(bot, limit=8, min_id=started.id):
            if message.out:
                continue
            value = (message.message or "").strip()
            if value:
                replies.append(value)
        if not replies:
            return {
                "status": "failed",
                "message": f"未收到 @{bot} 回复",
                "bot": bot,
                "balances": {},
                "phone": getattr(me, "phone", None),
            }
        balances = parse_okpay_balances("\n---\n".join(replies))
        return {
            "status": "success",
            "message": balance_message(balances, bot),
            "bot": bot,
            "balances": balances,
            "phone": getattr(me, "phone", None),
        }
    finally:
        await client.disconnect()

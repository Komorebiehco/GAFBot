"""Temporary encrypted account store for the existing getcode URL contract."""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

from cryptography.fernet import Fernet
from flask import Flask, jsonify, redirect, render_template, request
from telethon import TelegramClient
from telethon.sessions import StringSession

CODE_MAX_AGE = 600
KEYED_CODE = re.compile(
    r"(?:login\s*code|verification\s*code|code|\u9a8c\u8bc1\u7801|\u767b\u5f55\u7801|\u30b3\u30fc\u30c9|\u043a\u043e\u0434)\D{0,20}?(\d{5,6})(?!\d)",
    re.IGNORECASE,
)


def load_config():
    encrypted = os.environ["RELAY_ACCOUNTS_ENCRYPTED"].encode("ascii")
    decoded = Fernet(os.environ["RELAY_ENCRYPTION_KEY"].encode("ascii")).decrypt(encrypted)
    config = json.loads(decoded)
    if config.get("version") != 1 or not 1 <= len(config["accounts"]) <= 100:
        raise ValueError("invalid_relay_configuration")
    ids = set()
    for account in config["accounts"]:
        account_id = account["id"]
        if not re.fullmatch(r"[A-Za-z0-9]{12,32}", account_id) or account_id in ids:
            raise ValueError("invalid_relay_account_id")
        ids.add(account_id)
        if not re.fullmatch(r"[0-9a-f]{64}", account["token_hash"]):
            raise ValueError("invalid_relay_token_hash")
        if len(StringSession(account["session"]).auth_key.key) != 256:
            raise ValueError("invalid_relay_session")
    return config


def message_code(message, now):
    if not message.date or message.date.tzinfo is None:
        return None
    age = (now - message.date).total_seconds()
    if age < -30 or age > CODE_MAX_AGE:
        return None
    match = KEYED_CODE.search(message.message or "")
    if not match:
        return None
    return {"status": "ready", "code": match.group(1),
            "received_at": message.date.isoformat(),
            "code_expires_at": message.date.timestamp() + CODE_MAX_AGE}


async def telegram_code(account):
    client = TelegramClient(
        StringSession(account["session"]), account["api_id"], account["api_hash"],
        device_model="Desktop", system_version="Windows 10", app_version="5.1.7",
        lang_code="en", system_lang_code="en-US", receive_updates=False,
        timeout=10, connection_retries=1, request_retries=0,
        flood_sleep_threshold=0, auto_reconnect=False,
    )
    try:
        await client.connect()
        me = await client.get_me()
        if not me or me.id != account["user_id"]:
            return {"status": "session_unavailable", "code": None, "received_at": None}
        messages = await client.get_messages(777000, limit=8)
        now = datetime.now(timezone.utc)
        for message in messages:
            result = message_code(message, now)
            if result:
                return result
        return {"status": "waiting", "code": None, "received_at": None}
    finally:
        await client.disconnect()


def create_app(config=None, lookup=None):
    config = load_config() if config is None else config
    lookup = telegram_code if lookup is None else lookup
    app = Flask(__name__)
    app.config.update(MAX_CONTENT_LENGTH=1024, JSON_SORT_KEYS=False)
    logging.getLogger("telethon").setLevel(logging.CRITICAL)
    accounts = {account["id"]: account for account in config["accounts"]}
    locks = {account_id: threading.Lock() for account_id in accounts}
    cache = {}
    dummy_hash = "0" * 64
    forward_base = os.getenv("RELAY_FORWARD_BASE", "")
    if forward_base and forward_base != "https://gafbot.coujidan3.dpdns.org":
        raise ValueError("invalid_forward_target")

    @app.after_request
    def private_response(response):
        response.headers["Cache-Control"] = "no-store, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
            "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
        )
        return response

    @app.get("/healthz")
    def health():
        return jsonify(ok=True, version=1, accounts_loaded=len(accounts),
                       backend="supabase" if forward_base else "encrypted_config")

    @app.get("/getcode")
    def getcode():
        account_id = request.args.get("id", "")
        token = request.args.get("token", "")
        account = accounts.get(account_id)
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        matched = hmac.compare_digest(token_hash, account["token_hash"] if account else dummy_hash)
        authenticated = bool(account and 32 <= len(token) <= 128 and matched
                             and account["expires_at"] > time.time())
        as_json = request.args.get("format") == "json" or request.accept_mimetypes.best == "application/json"

        def respond(data, status_code):
            if as_json:
                return jsonify(data), status_code
            return render_template("code.html", result=data), status_code

        if not authenticated:
            return respond({"ok": False, "status": "invalid_link", "code": None}, 404)
        if forward_base:
            query = {"id": account_id, "token": token}
            if as_json:
                query["format"] = "json"
            return redirect(forward_base + "/getcode?" + urlencode(query), code=307)
        lock = locks[account_id]
        if not lock.acquire(blocking=False):
            response, status_code = respond({"ok": False, "status": "busy", "code": None}, 429)
            if hasattr(response, "headers"):
                response.headers["Retry-After"] = "3"
            return response, status_code
        try:
            cached_at, data = cache.get(account_id, (0, None))
            if data and data.get("code_expires_at", float("inf")) < time.time():
                data = None
            if not data or time.monotonic() - cached_at >= 8:
                try:
                    data = asyncio.run(asyncio.wait_for(lookup(account), timeout=32))
                    cache[account_id] = (time.monotonic(), data)
                except Exception as exc:
                    # Log neither tokens, raw Telegram messages nor exception text.
                    app.logger.warning("code_lookup_failed type=%s", type(exc).__name__)
                    data = {"status": "temporarily_unavailable", "code": None, "received_at": None}
            if data.get("code") and data.get("code_expires_at", 0) <= time.time():
                data = {"status": "waiting", "code": None, "received_at": None}
            success = data["status"] in ("ready", "waiting")
            return respond({"ok": success, "phone": account["phone"], **data}, 200 if success else 503)
        finally:
            lock.release()

    return app

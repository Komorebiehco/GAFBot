import base64
import hashlib
import hmac
import json
import os
import secrets
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import requests
from cryptography.fernet import Fernet, InvalidToken


class StoreError(RuntimeError):
    pass


def utc_now():
    return datetime.now(timezone.utc)


def iso_now():
    return utc_now().isoformat()


def mask_phone(value):
    text = "".join(ch for ch in str(value or "") if ch.isdigit())
    if not text:
        return "Unknown account"
    if len(text) <= 4:
        return "*" * len(text)
    return f"+{'*' * min(8, len(text) - 4)}{text[-4:]}"


def full_phone(value):
    text = "".join(ch for ch in str(value or "") if ch.isdigit())
    return f"+{text}" if text else "Unknown account"


class SupabaseStore:
    AUTOMATION_SETTINGS_OBJECT = "settings/automation.json.enc"
    PROXY_POOL_OBJECT = "settings/proxies.json.enc"

    def __init__(self):
        self.url = os.getenv("SUPABASE_URL", "").rstrip("/")
        self.key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
        self.bucket = os.getenv("SUPABASE_STORAGE_BUCKET", "gafbot-private")
        encryption_key = os.getenv("SESSION_ENCRYPTION_KEY", "")
        self.configured = bool(self.url and self.key and encryption_key)
        self.fernet = Fernet(encryption_key.encode()) if self.configured else None
        self.http = requests.Session()

    def require_configured(self):
        if not self.configured:
            raise StoreError("Supabase persistence is not configured")

    @property
    def headers(self):
        return {
            "apikey": self.key,
            "Authorization": f"Bearer {self.key}",
            "Content-Type": "application/json",
        }

    def _rest(self, method, table, params=None, payload=None, prefer=None):
        self.require_configured()
        headers = dict(self.headers)
        if prefer:
            headers["Prefer"] = prefer
        response = self.http.request(
            method,
            f"{self.url}/rest/v1/{table}",
            headers=headers,
            params=params,
            json=payload,
            timeout=20,
        )
        if not response.ok:
            raise StoreError(f"Supabase {table} request failed ({response.status_code})")
        if not response.content:
            return None
        return response.json()

    def _rpc(self, function_name, payload):
        self.require_configured()
        response = self.http.post(
            f"{self.url}/rest/v1/rpc/{function_name}",
            headers=self.headers,
            json=payload,
            timeout=20,
        )
        if not response.ok:
            raise StoreError(f"Supabase RPC failed ({response.status_code})")

    def load_users(self):
        rows = self._rest(
            "GET",
            "gafbot_users",
            params={"select": "telegram_id,full_name,username,status"},
        )
        return {
            str(row["telegram_id"]): {
                "id": int(row["telegram_id"]),
                "full_name": row.get("full_name") or "",
                "username": row.get("username"),
                "status": row.get("status") or "free",
            }
            for row in rows
        }

    def save_users(self, users):
        rows = [
            {
                "telegram_id": int(user_id),
                "full_name": value.get("full_name") or "",
                "username": value.get("username"),
                "status": value.get("status") or "free",
                "updated_at": iso_now(),
            }
            for user_id, value in users.items()
        ]
        if rows:
            self._rest(
                "POST",
                "gafbot_users",
                params={"on_conflict": "telegram_id"},
                payload=rows,
                prefer="resolution=merge-duplicates,return=minimal",
            )

    def load_orders(self):
        rows = self._rest("GET", "gafbot_orders", params={"select": "*"})
        return {
            row["order_id"]: {
                "user_id": int(row["user_id"]),
                "chat_id": int(row["chat_id"]),
                "created_time": float(row["created_time"]),
                "status": row.get("status") or "pending",
            }
            for row in rows
        }

    def upsert_order(self, order_id, value):
        row = {
            "order_id": str(order_id),
            "user_id": int(value["user_id"]),
            "chat_id": int(value["chat_id"]),
            "created_time": float(value["created_time"]),
            "status": value.get("status") or "pending",
            "updated_at": iso_now(),
        }
        self._rest(
            "POST",
            "gafbot_orders",
            params={"on_conflict": "order_id"},
            payload=row,
            prefer="resolution=merge-duplicates,return=minimal",
        )

    def delete_order(self, order_id):
        self._rest("DELETE", "gafbot_orders", params={"order_id": f"eq.{order_id}"})

    def _encrypt_json(self, value):
        raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
        return self.fernet.encrypt(raw).decode()

    def _decrypt_json(self, value):
        return json.loads(self.fernet.decrypt(value.encode()).decode())

    @staticmethod
    def _token_hash(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def _storage_request(self, method, object_path, data=None, allow_missing=False, fresh=False):
        self.require_configured()
        headers = {
            "apikey": self.key,
            "Authorization": f"Bearer {self.key}",
        }
        if method in ("POST", "PUT"):
            headers.update({"Content-Type": "application/octet-stream", "x-upsert": "true"})
        read_options = {}
        if method == "GET" and fresh:
            # Private Storage responses can still be cached at the CDN edge.
            headers["Cache-Control"] = "no-cache"
            read_options["params"] = {"_fresh": secrets.token_hex(12)}
        path = "/".join(quote(part, safe="") for part in object_path.split("/"))
        response = self.http.request(
            method,
            f"{self.url}/storage/v1/object/{self.bucket}/{path}",
            headers=headers,
            data=data,
            timeout=30,
            **read_options,
        )
        if not response.ok:
            if allow_missing and method == "GET" and response.status_code in (400, 404):
                try:
                    error = response.json()
                except ValueError:
                    error = {}
                if isinstance(error, dict) and (
                    error.get("code") == "NoSuchKey"
                    or error.get("error") == "NoSuchKey"
                    or (str(error.get("statusCode")) == "404"
                        and error.get("message") == "Object not found")
                ):
                    return None
            raise StoreError(f"Supabase storage request failed ({response.status_code})")
        return response.content

    @staticmethod
    def default_automation_settings():
        def bounded_int(name, default, minimum, maximum):
            try:
                value = int(os.getenv(name, str(default)))
            except (TypeError, ValueError):
                value = default
            return max(minimum, min(value, maximum))

        return {
            "auto_api_rotation": False,
            "auto_kick_devices": os.getenv("BATCH_AUTO_KICK_DEVICES", "false").strip().lower()
            in {"1", "true", "yes", "on"},
            "auto_kick_retry": os.getenv("BATCH_AUTO_KICK_RETRY", "false").strip().lower()
            in {"1", "true", "yes", "on"},
            "auto_proxy_check": os.getenv("PROXY_AUTO_CHECK", "false").strip().lower()
            in {"1", "true", "yes", "on"},
            "periodic_kick_hours": bounded_int("BATCH_PERIODIC_KICK_HOURS", 24, 1, 168),
            "retry_hours": bounded_int("BATCH_RETRY_HOURS", 12, 1, 168),
            "scan_interval_seconds": bounded_int("BATCH_RETRY_INTERVAL", 1800, 60, 86400),
            "proxy_check_interval_minutes": bounded_int(
                "PROXY_AUTO_CHECK_INTERVAL_MINUTES", 30, 1, 1440
            ),
            "proxy_check_sample_size": bounded_int(
                "PROXY_AUTO_CHECK_SAMPLE_SIZE", 50, 1, 50
            ),
        }

    def load_automation_settings(self, strict=False):
        settings = self.default_automation_settings()
        if not self.configured:
            return settings
        try:
            encrypted = self._storage_request("GET", self.AUTOMATION_SETTINGS_OBJECT, fresh=strict)
            saved = self._decrypt_json(encrypted.decode())
        except (StoreError, InvalidToken, UnicodeDecodeError, ValueError, TypeError, json.JSONDecodeError):
            if strict:
                raise StoreError("Automation settings could not be read") from None
            return settings
        if strict and not isinstance(saved, dict):
            raise StoreError("Invalid automation settings")
        if isinstance(saved, dict):
            settings["auto_api_rotation"] = saved.get("auto_api_rotation") is True
            auto_kick_devices = saved.get("auto_kick_devices")
            if isinstance(auto_kick_devices, bool):
                settings["auto_kick_devices"] = auto_kick_devices
            enabled = saved.get("auto_kick_retry")
            if isinstance(enabled, bool):
                settings["auto_kick_retry"] = enabled
            auto_proxy_check = saved.get("auto_proxy_check")
            if isinstance(auto_proxy_check, bool):
                settings["auto_proxy_check"] = auto_proxy_check
            try:
                settings["periodic_kick_hours"] = max(
                    1,
                    min(
                        int(saved.get("periodic_kick_hours", settings["periodic_kick_hours"])),
                        168,
                    ),
                )
                settings["retry_hours"] = max(
                    1, min(int(saved.get("retry_hours", settings["retry_hours"])), 168)
                )
                settings["scan_interval_seconds"] = max(
                    60,
                    min(
                        int(saved.get("scan_interval_seconds", settings["scan_interval_seconds"])),
                        86400,
                    ),
                )
                settings["proxy_check_interval_minutes"] = max(
                    1,
                    min(
                        int(
                            saved.get(
                                "proxy_check_interval_minutes",
                                settings["proxy_check_interval_minutes"],
                            )
                        ),
                        1440,
                    ),
                )
                settings["proxy_check_sample_size"] = max(
                    1,
                    min(
                        int(
                            saved.get(
                                "proxy_check_sample_size",
                                settings["proxy_check_sample_size"],
                            )
                        ),
                        50,
                    ),
                )
            except (TypeError, ValueError):
                pass
        return settings

    def save_automation_settings(self, settings, actor=None):
        self.require_configured()
        normalized = {
            "auto_api_rotation": settings.get("auto_api_rotation") is True,
            "auto_kick_devices": bool(settings.get("auto_kick_devices", False)),
            "auto_kick_retry": bool(settings["auto_kick_retry"]),
            "auto_proxy_check": bool(settings.get("auto_proxy_check", False)),
            "periodic_kick_hours": max(
                1, min(int(settings.get("periodic_kick_hours", 24)), 168)
            ),
            "retry_hours": max(1, min(int(settings["retry_hours"]), 168)),
            "scan_interval_seconds": max(60, min(int(settings["scan_interval_seconds"]), 86400)),
            "proxy_check_interval_minutes": max(
                1, min(int(settings.get("proxy_check_interval_minutes", 30)), 1440)
            ),
            "proxy_check_sample_size": max(
                1, min(int(settings.get("proxy_check_sample_size", 50)), 50)
            ),
            "updated_at": iso_now(),
        }
        encrypted = self.fernet.encrypt(
            json.dumps(normalized, ensure_ascii=False, separators=(",", ":")).encode()
        )
        self._storage_request("POST", self.AUTOMATION_SETTINGS_OBJECT, encrypted)
        self.audit(
            actor,
            "automation.settings.update",
            "auto_kick_retry",
            {
                "auto_api_rotation": normalized["auto_api_rotation"],
                "auto_kick_devices": normalized["auto_kick_devices"],
                "enabled": normalized["auto_kick_retry"],
                "auto_proxy_check": normalized["auto_proxy_check"],
                "periodic_kick_hours": normalized["periodic_kick_hours"],
                "retry_hours": normalized["retry_hours"],
                "scan_interval_seconds": normalized["scan_interval_seconds"],
                "proxy_check_interval_minutes": normalized[
                    "proxy_check_interval_minutes"
                ],
                "proxy_check_sample_size": normalized["proxy_check_sample_size"],
            },
        )
        return normalized

    def load_proxy_pool(self, strict=False):
        empty_pool = {"version": 1, "updated_at": None, "items": []}
        if not self.configured:
            if strict:
                self.require_configured()
            return empty_pool
        try:
            encrypted = self._storage_request("GET", self.PROXY_POOL_OBJECT)
            saved = self._decrypt_json(encrypted.decode())
        except (StoreError, InvalidToken, UnicodeDecodeError, ValueError, TypeError, json.JSONDecodeError):
            if strict:
                raise StoreError("Proxy pool could not be read") from None
            return empty_pool
        if strict and (not isinstance(saved, dict) or not isinstance(saved.get("items"), list)):
            raise StoreError("Invalid proxy pool")
        return saved if isinstance(saved, dict) else empty_pool

    def save_proxy_pool(self, pool, actor=None, action="proxy.pool.update", detail=None):
        self.require_configured()
        encrypted = self._encrypt_json(pool).encode()
        self._storage_request("POST", self.PROXY_POOL_OBJECT, encrypted)
        self.audit(actor, action, "proxy_pool", detail or {})

    def create_account(self, session_path, config, created_by=None):
        self.require_configured()
        config = dict(config or {})
        settings = self.load_automation_settings()
        created_at = utc_now()
        config.setdefault("periodic_kick_enabled", True)
        config.setdefault("periodic_kick_interval_hours", None)
        config.setdefault("periodic_kick_last_at", None)
        config.setdefault("periodic_kick_last_status", None)
        config.setdefault("periodic_kick_last_message", "")
        if config.get("periodic_kick_enabled") is True:
            config.setdefault(
                "periodic_kick_next_at",
                (created_at + timedelta(hours=settings["periodic_kick_hours"])).isoformat(),
            )
        else:
            config["periodic_kick_next_at"] = None
        account_id = secrets.token_urlsafe(9).replace("-", "").replace("_", "")
        access_token = secrets.token_urlsafe(32)
        object_path = f"sessions/{account_id}.session.enc"
        encrypted_session = self.fernet.encrypt(Path(session_path).read_bytes())
        self._storage_request("POST", object_path, encrypted_session)
        row = {
            "id": account_id,
            "display_phone": mask_phone(config.get("phone")),
            "status": "unknown",
            "status_message": "Pending first check",
            "proxy_label": config.get("proxy_label") or "Pool / automatic",
            "config_ciphertext": self._encrypt_json(config),
            "session_object": object_path,
            "api_token_hash": self._token_hash(access_token),
            "api_token_ciphertext": self.fernet.encrypt(access_token.encode()).decode(),
            "api_expires_at": (utc_now() + timedelta(days=30)).isoformat(),
            "created_by": int(created_by) if created_by else None,
            "updated_at": iso_now(),
        }
        account_created = False
        try:
            self._rest("POST", "gafbot_accounts", payload=row, prefer="return=minimal")
            account_created = True
            self.account_operation_complete(
                account_id,
                "convert_api",
                True,
                "账号已转换并导入",
                {"source": "telegram_bot"},
            )
        except Exception:
            if account_created:
                try:
                    self._rest("DELETE", "gafbot_accounts", params={"id": f"eq.{account_id}"})
                except StoreError:
                    pass
            self._storage_request("DELETE", object_path)
            raise
        self.audit(created_by, "account.import", account_id, {"phone": row["display_phone"]})
        return {"id": account_id, "token": access_token}

    def list_accounts(self):
        rows = self._rest(
            "GET",
            "gafbot_accounts",
            params={
                "select": (
                    "id,display_phone,status,status_message,proxy_label,api_expires_at,"
                    "created_at,updated_at,last_checked_at,config_ciphertext"
                ),
                "order": "created_at.desc",
            },
        )
        operations = self._rest(
            "GET",
            "gafbot_account_operations",
            params={
                "select": "account_id,operation,status,message,detail,started_at,completed_at,updated_at"
            },
        )
        by_account = {}
        for operation in operations or []:
            account_id = operation.pop("account_id")
            by_account.setdefault(account_id, {})[operation["operation"]] = operation
        for row in rows or []:
            encrypted_config = row.pop("config_ciphertext", "")
            try:
                config = self._decrypt_json(encrypted_config)
                row["phone"] = full_phone(config.get("phone"))
                row["note"] = str(config.get("panel_note") or "")[:500]
                row["premium"] = self._optional_bool(config.get("premium", config.get("is_premium")))
                interval = config.get("periodic_kick_interval_hours")
                if isinstance(interval, bool) or not isinstance(interval, (int, float)):
                    interval = None
                elif not 1 <= interval <= 168:
                    interval = None
                elif float(interval).is_integer():
                    interval = int(interval)
                row["periodic_kick"] = {
                    "enabled": config.get("periodic_kick_enabled") is True,
                    "interval_hours": interval,
                    "next_at": config.get("periodic_kick_next_at"),
                    "last_at": config.get("periodic_kick_last_at"),
                    "last_status": config.get("periodic_kick_last_status"),
                    "last_message": str(config.get("periodic_kick_last_message") or "")[:500],
                }
            except Exception:
                row["phone"] = row.get("display_phone") or "Unknown account"
                row["note"] = ""
                row["premium"] = None
                row["periodic_kick"] = {
                    "enabled": False,
                    "interval_hours": None,
                    "next_at": None,
                    "last_at": None,
                    "last_status": None,
                    "last_message": "",
                }
            row["operations"] = by_account.get(row["id"], {})
        return rows

    @staticmethod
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

    def list_account_operations(self, operation=None, status=None):
        params = {
            "select": (
                "account_id,operation,status,message,detail,started_at,completed_at,updated_at"
            ),
            "order": "updated_at.asc",
        }
        if operation:
            self._validate_operation(operation)
            params["operation"] = f"eq.{operation}"
        if status:
            if status not in {"pending", "success", "failed"}:
                raise StoreError("Invalid account operation status")
            params["status"] = f"eq.{status}"
        return self._rest("GET", "gafbot_account_operations", params=params) or []

    def get_account(self, account_id):
        rows = self._rest(
            "GET",
            "gafbot_accounts",
            params={"select": "*", "id": f"eq.{account_id}", "limit": "1"},
        )
        if not rows:
            raise StoreError("Account not found")
        row = rows[0]
        row["config"] = self._decrypt_json(row.pop("config_ciphertext"))
        return row

    @contextmanager
    def materialize_account(self, account_id):
        row = self.get_account(account_id)
        with tempfile.TemporaryDirectory(prefix="gafbot-account-") as tmp:
            session_path = Path(tmp) / f"{account_id}.session"
            json_path = Path(tmp) / f"{account_id}.json"
            encrypted = self._storage_request("GET", row["session_object"])
            session_path.write_bytes(self.fernet.decrypt(encrypted))
            json_path.write_text(json.dumps(row["config"], ensure_ascii=False), encoding="utf-8")
            yield row, str(session_path), str(json_path)

    def verify_account_token(self, account_id, token):
        if not token:
            return False
        rows = self._rest(
            "GET",
            "gafbot_accounts",
            params={
                "select": "api_token_hash,api_expires_at",
                "id": f"eq.{account_id}",
                "limit": "1",
            },
        )
        if not rows:
            return False
        row = rows[0]
        expires_at = datetime.fromisoformat(row["api_expires_at"].replace("Z", "+00:00"))
        return expires_at > utc_now() and hmac.compare_digest(
            row["api_token_hash"], self._token_hash(token)
        )

    def rotate_account_token(self, account_id, actor=None, expected=None, automatic=False):
        token = secrets.token_urlsafe(32)
        expires_at = (utc_now() + timedelta(days=30)).isoformat()
        params = {"id": f"eq.{account_id}"}
        if expected is not None:
            params.update(api_token_hash="eq." + expected["api_token_hash"],
                          api_expires_at="eq." + expected["api_expires_at"])
        rows = self._rest(
            "PATCH",
            "gafbot_accounts",
            params=params,
            payload={
                "api_token_hash": self._token_hash(token),
                "api_token_ciphertext": self.fernet.encrypt(token.encode()).decode(),
                "api_expires_at": expires_at,
                "updated_at": iso_now(),
            },
            prefer="return=representation",
        )
        if not rows:
            if expected is not None:
                return None
            raise StoreError("Account not found")
        self.audit(actor, "account.auto_rotate_link" if automatic else "account.rotate_link", account_id,
                   {"expires_at": expires_at} if automatic else None)
        return token, expires_at

    def rotate_due_account_tokens(self):
        if self.load_automation_settings(strict=True).get("auto_api_rotation") is not True:
            return {"enabled": False, "due": 0, "rotated": 0, "skipped": 0, "failed": 0}
        # Keyset pagination remains stable while successful updates leave the due set.
        cutoff = (utc_now() + timedelta(minutes=10)).isoformat()
        result = {"enabled": True, "due": 0, "rotated": 0, "skipped": 0, "failed": 0}
        cursor = None
        while True:
            params = {"select": "id,api_token_hash,api_expires_at", "api_expires_at": "lte." + cutoff,
                      "order": "id.asc", "limit": "100"}
            if cursor:
                params["id"] = "gt." + cursor
            rows = self._rest("GET", "gafbot_accounts", params=params) or []
            for row in rows:
                result["due"] += 1
                try:
                    rotated = self.rotate_account_token(row["id"], expected=row, automatic=True)
                    result["rotated" if rotated else "skipped"] += 1
                except (StoreError, requests.RequestException):
                    result["failed"] += 1
            if len(rows) < 100:
                return result
            cursor = rows[-1]["id"]

    def current_account_token(self, account_id, actor=None):
        for _ in range(3):
            rows = self._rest("GET", "gafbot_accounts", params={
                "select": "api_token_ciphertext,api_token_hash,api_expires_at",
                "id": f"eq.{account_id}", "limit": "1"})
            if not rows:
                raise StoreError("Account not found")
            row = rows[0]
            expires_at = datetime.fromisoformat(row["api_expires_at"].replace("Z", "+00:00"))
            encrypted_token = row.get("api_token_ciphertext")
            if not encrypted_token or expires_at <= utc_now():
                rotated = self.rotate_account_token(account_id, actor, expected=row)
                if rotated:
                    return rotated
                continue
            token = self.fernet.decrypt(encrypted_token.encode()).decode()
            self.audit(actor, "account.open_link", account_id)
            return token, row["api_expires_at"]
        raise StoreError("Link changed concurrently; please retry")

    def update_account_config(self, account_id, config, actor=None, action="account.config"):
        self._rest(
            "PATCH",
            "gafbot_accounts",
            params={"id": f"eq.{account_id}"},
            payload={
                "display_phone": mask_phone(config.get("phone")),
                "config_ciphertext": self._encrypt_json(config),
                "updated_at": iso_now(),
            },
            prefer="return=minimal",
        )
        self.audit(actor, action, account_id)

    def replace_account_material(self, account_id, session_path, config, actor=None):
        row = self.get_account(account_id)
        old_object = row["session_object"]
        new_object = f"sessions/{account_id}-{secrets.token_hex(6)}.session.enc"
        encrypted_session = self.fernet.encrypt(Path(session_path).read_bytes())
        self._storage_request("POST", new_object, encrypted_session)
        try:
            self._rest(
                "PATCH",
                "gafbot_accounts",
                params={"id": f"eq.{account_id}"},
                payload={
                    "display_phone": mask_phone(config.get("phone")),
                    "config_ciphertext": self._encrypt_json(config),
                    "session_object": new_object,
                    "updated_at": iso_now(),
                },
                prefer="return=minimal",
            )
        except Exception:
            self._storage_request("DELETE", new_object)
            raise
        try:
            self._storage_request("DELETE", old_object)
        except StoreError:
            pass
        self.audit(actor, "account.replace_session", account_id)

    @staticmethod
    def _validate_operation(operation):
        if operation not in {
            "two_fa",
            "kick_devices",
            "prevent_recovery",
            "convert_api",
            "okpay_balance",
        }:
            raise StoreError("Invalid account operation")

    def account_operation_start(self, account_id, operation, message="处理中", detail=None):
        self._validate_operation(operation)
        now = iso_now()
        self._rest(
            "POST",
            "gafbot_account_operations",
            params={"on_conflict": "account_id,operation"},
            payload={
                "account_id": account_id,
                "operation": operation,
                "status": "pending",
                "message": str(message)[:500],
                "detail": detail or {},
                "started_at": now,
                "completed_at": None,
                "updated_at": now,
            },
            prefer="resolution=merge-duplicates,return=minimal",
        )

    def account_operation_complete(
        self, account_id, operation, succeeded, message, detail=None
    ):
        self._validate_operation(operation)
        now = iso_now()
        existing = self._rest(
            "GET",
            "gafbot_account_operations",
            params={
                "select": "started_at",
                "account_id": f"eq.{account_id}",
                "operation": f"eq.{operation}",
                "limit": "1",
            },
        )
        started_at = existing[0]["started_at"] if existing else now
        self._rest(
            "POST",
            "gafbot_account_operations",
            params={"on_conflict": "account_id,operation"},
            payload={
                "account_id": account_id,
                "operation": operation,
                "status": "success" if succeeded else "failed",
                "message": str(message or "")[:500],
                "detail": detail or {},
                "started_at": started_at,
                "completed_at": now,
                "updated_at": now,
            },
            prefer="resolution=merge-duplicates,return=minimal",
        )

    def update_account_status(self, account_id, status, message, actor=None, action="account.check"):
        now = iso_now()
        self._rest(
            "PATCH",
            "gafbot_accounts",
            params={"id": f"eq.{account_id}"},
            payload={
                "status": status,
                "status_message": str(message)[:4000],
                "last_checked_at": now,
                "updated_at": now,
            },
            prefer="return=minimal",
        )
        self.audit(actor, action, account_id, {"status": status})

    def delete_account(self, account_id, actor=None):
        row = self.get_account(account_id)
        self._storage_request("DELETE", row["session_object"])
        self._rest("DELETE", "gafbot_accounts", params={"id": f"eq.{account_id}"})
        self.audit(actor, "account.delete", account_id)

    def audit(self, actor, action, target=None, detail=None):
        if not self.configured:
            return
        try:
            self._rest(
                "POST",
                "gafbot_audit_logs",
                payload={
                    "actor_telegram_id": int(actor) if actor else None,
                    "action": action,
                    "target": target,
                    "detail": detail or {},
                },
                prefer="return=minimal",
            )
        except (StoreError, requests.RequestException):
            # Audit logging must not make authentication or account operations
            # unavailable when the optional log table/quota is degraded.
            return

    def list_audit(self, limit=100):
        try:
            return self._rest(
                "GET",
                "gafbot_audit_logs",
                params={"select": "*", "order": "created_at.desc", "limit": str(limit)},
            )
        except (StoreError, requests.RequestException):
            return []

    def load_proxy_check_state(self):
        rows = self._rest("GET", "gafbot_audit_logs", params={
            "select": "detail", "action": "eq.proxy.auto_check",
            "order": "created_at.desc", "limit": "1",
        })
        state = rows[0].get("detail") if rows else {}
        if not isinstance(state, dict):
            raise StoreError("Invalid proxy check state")
        return state

    def save_proxy_check_state(self, state):
        # Scheduler state must fail visibly rather than use best-effort audit().
        self._rest("POST", "gafbot_audit_logs", payload={
            "action": "proxy.auto_check", "target": "proxy_pool", "detail": state,
        }, prefer="return=minimal")

    def operation_start(self, operation, count):
        try:
            if count > 0:
                self._rpc(
                    "gafbot_operation_start",
                    {"operation_name": operation, "item_count": int(count)},
                )
            return True
        except (StoreError, requests.RequestException):
            return False

    def operation_complete(self, operation, succeeded):
        try:
            self._rpc(
                "gafbot_operation_complete",
                {"operation_name": operation, "succeeded": bool(succeeded)},
            )
            return True
        except (StoreError, requests.RequestException):
            return False

    def operation_stats(self):
        try:
            rows = self._rest(
                "GET",
                "gafbot_operation_stats",
                params={"select": "operation,success_count,failed_count,pending_count"},
            )
        except requests.RequestException as error:
            raise StoreError("无法读取操作统计，请稍后重试") from error
        return {row["operation"]: row for row in rows}

    def create_login_challenge(self, telegram_id, code):
        now = utc_now()
        rows = self._rest(
            "GET",
            "gafbot_login_challenges",
            params={"select": "created_at", "telegram_id": f"eq.{telegram_id}", "limit": "1"},
        )
        if rows:
            created = datetime.fromisoformat(rows[0]["created_at"].replace("Z", "+00:00"))
            if now - created < timedelta(seconds=60):
                raise StoreError("Please wait before requesting another code")
        salt = secrets.token_bytes(16)
        digest = hashlib.pbkdf2_hmac("sha256", code.encode(), salt, 120_000)
        payload = {
            "telegram_id": int(telegram_id),
            "code_hash": base64.urlsafe_b64encode(salt + digest).decode(),
            "expires_at": (now + timedelta(minutes=10)).isoformat(),
            "attempts": 0,
            "created_at": now.isoformat(),
        }
        self._rest(
            "POST",
            "gafbot_login_challenges",
            params={"on_conflict": "telegram_id"},
            payload=payload,
            prefer="resolution=merge-duplicates,return=minimal",
        )

    def verify_login_challenge(self, telegram_id, code):
        rows = self._rest(
            "GET",
            "gafbot_login_challenges",
            params={"select": "*", "telegram_id": f"eq.{telegram_id}", "limit": "1"},
        )
        if not rows:
            return False
        row = rows[0]
        expires = datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00"))
        if expires <= utc_now() or row["attempts"] >= 5:
            return False
        raw = base64.urlsafe_b64decode(row["code_hash"])
        expected = raw[16:]
        actual = hashlib.pbkdf2_hmac("sha256", code.encode(), raw[:16], 120_000)
        if not hmac.compare_digest(expected, actual):
            self._rest(
                "PATCH",
                "gafbot_login_challenges",
                params={"telegram_id": f"eq.{telegram_id}"},
                payload={"attempts": int(row["attempts"]) + 1},
            )
            return False
        self._rest(
            "DELETE",
            "gafbot_login_challenges",
            params={"telegram_id": f"eq.{telegram_id}"},
        )
        return True


store = SupabaseStore()

import asyncio
import hmac
import json
import os
import re
import secrets
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path

from flask import Flask, jsonify, redirect, render_template, request, send_file, session, url_for

from proxy_pool import (
    DEFAULT_PROXY_SAMPLE_SIZE,
    MAX_PROXY_SAMPLE_SIZE,
    ProxyPoolError,
    clear_proxy_pool,
    delete_proxy,
    import_proxy_sources,
    import_proxy_text,
    load_pool,
    pool_summary,
    public_pool_snapshot,
    sample_test_and_prune,
    set_proxy_enabled,
)
from supabase_store import StoreError, store
from proxy_maintenance import public_check_status
from account_groups import GroupConflict, load_groups, update_groups
from feature_controls import (
    FeatureConflict, FeatureDisabled, load_features, feature_rows, update_feature,
    require_features, request_features, settings_revision, settings_write_lock,
)


app = Flask(__name__)
app.secret_key = os.getenv("PANEL_SECRET_KEY") or secrets.token_hex(32)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("PANEL_COOKIE_SECURE", "true").lower() == "true",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    MAX_CONTENT_LENGTH=202 * 1024 * 1024,
)

PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD") or os.getenv("TAM_ADMIN_PASSWORD", "")
ADMIN_IDS = {
    value.strip()
    for value in os.getenv("ADMIN_ID", "").split(",")
    if value.strip().isdigit()
}
IMPORT_JOBS = {}
IMPORT_JOBS_LOCK = threading.Lock()
MAX_IMPORT_FILE_SIZE = 50 * 1024 * 1024
MAX_IMPORT_TOTAL_SIZE = 200 * 1024 * 1024
MAX_PROXY_IMPORT_FILE_SIZE = 5 * 1024 * 1024
MAX_PROXY_IMPORT_FILES = 20
MAX_PROXY_IMPORT_TOTAL_SIZE = 20 * 1024 * 1024
LOGIN_FAILURES = {}
LOGIN_FAILURES_LOCK = threading.Lock()
LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_MAX_FAILURES = 5
CODE_LOCKS = {}
CODE_LOCKS_GUARD = threading.Lock()
CODE_CACHE = {}


def current_admin():
    value = str(session.get("admin_id", ""))
    return value if value in ADMIN_IDS else None


def admin_actor():
    return next(iter(sorted(ADMIN_IDS)), None)


def login_client_key():
    return str(request.remote_addr or "unknown")


def login_failure_state(client_key):
    cutoff = time.time() - LOGIN_WINDOW_SECONDS
    with LOGIN_FAILURES_LOCK:
        attempts = [stamp for stamp in LOGIN_FAILURES.get(client_key, []) if stamp >= cutoff]
        LOGIN_FAILURES[client_key] = attempts
        return len(attempts), attempts[0] if attempts else None


def record_login_failure(client_key):
    with LOGIN_FAILURES_LOCK:
        LOGIN_FAILURES.setdefault(client_key, []).append(time.time())


def clear_login_failures(client_key):
    with LOGIN_FAILURES_LOCK:
        LOGIN_FAILURES.pop(client_key, None)


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_admin():
            if request.path.startswith("/api/"):
                return jsonify(error="Authentication required"), 401
            return redirect(url_for("login_page"))
        if request.method in {"POST", "PATCH", "DELETE"}:
            body = request.get_json(silent=True) if request.is_json else request.form.to_dict()
            keys = request_features(request.endpoint, body)
            if keys:
                invalid = require_csrf()
                if invalid:
                    return invalid
                require_features(store, *keys)
        return view(*args, **kwargs)

    return wrapped


def require_csrf():
    supplied = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
    if not supplied or not secrets.compare_digest(supplied, session.get("csrf_token", "")):
        return jsonify(error="Invalid request token"), 403
    return None


@app.after_request
def secure_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self' https://unpkg.com; style-src 'self'; "
        "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'"
    )
    if request.path.startswith(("/getcode", "/auth", "/api/")):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.errorhandler(FeatureDisabled)
def handle_feature_disabled(error):
    return jsonify(error=str(error), code="feature_disabled"), 403


@app.errorhandler(FeatureConflict)
def handle_feature_conflict(error):
    return jsonify(error=str(error), code="settings_conflict"), 409


@app.errorhandler(StoreError)
def handle_store_error(error):
    message = str(error) or "Supabase 持久化服务暂不可用"
    if request.path.startswith("/api/") or request.path.startswith("/auth/"):
        return jsonify(error=message, code="persistence_unavailable"), 503
    return f"服务暂不可用：{message}", 503


@app.get("/healthz")
def health():
    return jsonify(
        status="ok",
        persistence="supabase" if store.configured else "missing",
        version="gafbot-supabase-batch-v1",
    )


@app.get("/favicon.ico")
def favicon():
    return "", 204


@app.get("/login")
def login_page():
    if current_admin():
        return redirect(url_for("dashboard"))
    if not session.get("csrf_token"):
        session["csrf_token"] = secrets.token_urlsafe(24)
    return render_template("login.html", csrf_token=session["csrf_token"])


@app.post("/auth/login")
def password_login():
    invalid = require_csrf()
    if invalid:
        return invalid
    client_key = login_client_key()
    failures, first_failure = login_failure_state(client_key)
    if failures >= LOGIN_MAX_FAILURES:
        retry_after = max(1, int(LOGIN_WINDOW_SECONDS - (time.time() - first_failure)))
        response = jsonify(error="Too many login attempts")
        response.headers["Retry-After"] = str(retry_after)
        return response, 429
    if not ADMIN_PASSWORD or not admin_actor():
        return jsonify(error="Authentication service is not configured"), 503
    supplied = str((request.get_json(silent=True) or {}).get("password", ""))
    if not hmac.compare_digest(supplied, ADMIN_PASSWORD):
        record_login_failure(client_key)
        return jsonify(error="Invalid administrator password"), 401
    actor = admin_actor()
    clear_login_failures(client_key)
    session.clear()
    session.permanent = True
    session["admin_id"] = actor
    session["csrf_token"] = secrets.token_urlsafe(24)
    store.audit(actor, "admin.login")
    return jsonify(ok=True, redirect=url_for("dashboard"), csrf_token=session["csrf_token"])


@app.post("/auth/logout")
@login_required
def logout():
    invalid = require_csrf()
    if invalid:
        return invalid
    actor = current_admin()
    session.clear()
    store.audit(actor, "admin.logout")
    return jsonify(ok=True)


@app.get("/")
@login_required
def dashboard():
    return render_template(
        "dashboard.html",
        admin_id=current_admin(),
        csrf_token=session["csrf_token"],
    )


@app.get("/api/accounts")
@login_required
def accounts_api():
    return jsonify(items=store.list_accounts())


@app.get("/api/account-groups")
@login_required
def account_groups_api():
    return jsonify(load_groups(store))


@app.post("/api/account-groups/<action>")
@login_required
def update_account_groups_api(action):
    invalid = require_csrf()
    if invalid:
        return invalid
    try:
        return jsonify(update_groups(store, action, request.get_json(silent=True), current_admin()))
    except GroupConflict as exc:
        return jsonify(error=str(exc)), 409
    except ValueError as exc:
        return jsonify(error=str(exc)), 400


@app.patch("/api/accounts/<account_id>/note")
@login_required
def update_account_note_api(account_id):
    invalid = require_csrf()
    if invalid:
        return invalid
    body = request.get_json(silent=True) or {}
    note = body.get("note", "")
    if not isinstance(note, str):
        return jsonify(error="备注格式无效"), 400
    if len(note) > 500 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", note):
        return jsonify(error="备注不能超过 500 个字符或包含控制字符"), 400
    try:
        row = store.get_account(account_id)
        config = row.get("config") or {}
        if note.strip():
            config["panel_note"] = note.strip()
        else:
            config.pop("panel_note", None)
        store.update_account_config(account_id, config, current_admin(), "account.note")
        return jsonify(ok=True, note=note.strip())
    except StoreError as exc:
        return jsonify(error=str(exc)), 404


def _periodic_kick_payload(body):
    enabled = body.get("enabled")
    interval = body.get("interval_hours")
    if not isinstance(enabled, bool):
        raise ValueError("周期踢设备开关格式无效")
    if interval is not None and (
        isinstance(interval, bool)
        or not isinstance(interval, int)
        or not 1 <= interval <= 168
    ):
        raise ValueError("账号周期必须为 1 到 168 小时，留空则使用全局默认值")
    return enabled, interval


def _save_periodic_kick(account_id, enabled, interval, actor):
    row = store.get_account(account_id)
    config = dict(row.get("config") or {})
    settings = store.load_automation_settings()
    effective_hours = interval or settings.get("periodic_kick_hours", 24)
    config["periodic_kick_enabled"] = enabled
    config["periodic_kick_interval_hours"] = interval
    config["periodic_kick_next_at"] = (
        (datetime.now(timezone.utc) + timedelta(hours=effective_hours)).isoformat()
        if enabled
        else None
    )
    store.update_account_config(
        account_id,
        config,
        actor,
        "account.periodic_kick.settings",
    )
    return {
        "enabled": enabled,
        "interval_hours": interval,
        "effective_interval_hours": effective_hours,
        "next_at": config["periodic_kick_next_at"],
        "last_at": config.get("periodic_kick_last_at"),
        "last_status": config.get("periodic_kick_last_status"),
        "last_message": str(config.get("periodic_kick_last_message") or "")[:500],
    }


@app.patch("/api/accounts/<account_id>/periodic-kick")
@login_required
def update_account_periodic_kick_api(account_id):
    invalid = require_csrf()
    if invalid:
        return invalid
    try:
        enabled, interval = _periodic_kick_payload(request.get_json(silent=True) or {})
        periodic = _save_periodic_kick(
            account_id,
            enabled,
            interval,
            current_admin(),
        )
        return jsonify(ok=True, periodic_kick=periodic)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except StoreError as exc:
        return jsonify(error=str(exc)), 404


@app.patch("/api/accounts/periodic-kick")
@login_required
def update_accounts_periodic_kick_api():
    invalid = require_csrf()
    if invalid:
        return invalid
    body = request.get_json(silent=True) or {}
    account_ids = body.get("account_ids")
    if (
        not isinstance(account_ids, list)
        or not account_ids
        or len(account_ids) > 500
        or any(not isinstance(value, str) or not value.strip() for value in account_ids)
    ):
        return jsonify(error="请选择有效的账号列表，一次最多 500 个"), 400
    try:
        enabled, interval = _periodic_kick_payload(body)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    results = []
    for account_id in dict.fromkeys(account_ids):
        try:
            periodic = _save_periodic_kick(
                account_id,
                enabled,
                interval,
                current_admin(),
            )
            results.append({"account_id": account_id, "ok": True, "periodic_kick": periodic})
        except StoreError as exc:
            results.append({"account_id": account_id, "ok": False, "message": str(exc)})
    succeeded = sum(1 for item in results if item["ok"])
    return jsonify(
        ok=succeeded == len(results),
        total=len(results),
        succeeded=succeeded,
        failed=len(results) - succeeded,
        results=results,
    )


def _env_int(name, default, minimum=0, maximum=86400):
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(value, maximum))


@app.get("/api/capabilities")
@login_required
def capabilities_api():
    settings = store.load_automation_settings(strict=True)
    features = load_features(store)
    accounts = store.list_accounts()
    pending_retry = 0
    periodic_accounts = 0
    for account in accounts:
        if (account.get("periodic_kick") or {}).get("enabled") is True:
            periodic_accounts += 1
        operation = (account.get("operations") or {}).get("kick_devices") or {}
        detail = operation.get("detail") or {}
        if detail.get("source") == "telegram_batch" and operation.get("status") != "success":
            pending_retry += 1
    return jsonify(
        features=feature_rows(features),
        feature_revision=features["revision"],
        automation_revision=settings_revision(settings),
        automation={
            "auto_api_rotation": settings.get("auto_api_rotation", False),
            "auto_kick_devices": settings.get("auto_kick_devices", False),
            "auto_kick_retry": settings["auto_kick_retry"],
            "auto_proxy_check": settings.get("auto_proxy_check", False),
            "periodic_kick_hours": settings.get("periodic_kick_hours", 24),
            "periodic_kick_accounts": periodic_accounts,
            "retry_hours": settings["retry_hours"],
            "retry_interval_seconds": settings["scan_interval_seconds"],
            "proxy_check_interval_minutes": settings.get(
                "proxy_check_interval_minutes", 30
            ),
            "proxy_check_sample_size": settings.get("proxy_check_sample_size", 50),
            "pending_retry_accounts": pending_retry,
            "source": "Supabase 加密自动化设置 + 操作记录",
        },
        integrations={
            "supabase": bool(store.configured),
            "password_auth": bool(ADMIN_PASSWORD and ADMIN_IDS),
            "okpay": bool(os.getenv("OKPAY_ID") and os.getenv("OKPAY_TOKEN")),
            "join_gate": bool(os.getenv("START_JOIN_USERNAME")),
            "ads": sum(bool(os.getenv(f"ADS_{index}")) for index in range(1, 4)),
        },
    )


@app.patch("/api/features/<key>")
@login_required
def update_feature_api(key):
    invalid = require_csrf()
    if invalid:
        return invalid
    try:
        saved = update_feature(store, key, request.get_json(silent=True), current_admin())
    except FeatureConflict:
        raise
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    return jsonify(features=feature_rows(saved), feature_revision=saved["revision"])


@app.patch("/api/automation/settings")
@login_required
@settings_write_lock()
def update_automation_settings_api():
    invalid = require_csrf()
    if invalid:
        return invalid
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify(error="自动化设置格式无效"), 400
    current_settings = store.load_automation_settings(strict=True)
    if "revision" in body and body["revision"] != settings_revision(current_settings):
        raise FeatureConflict("自动化设置已被更新，请刷新后重试")
    auto_api_rotation = body.get("auto_api_rotation", current_settings.get("auto_api_rotation", False))
    if not isinstance(auto_api_rotation, bool):
        return jsonify(error="API 自动轮换开关格式无效"), 400
    auto_kick_devices = body.get(
        "auto_kick_devices", current_settings.get("auto_kick_devices", False)
    )
    enabled = body.get("auto_kick_retry", current_settings["auto_kick_retry"])
    auto_proxy_check = body.get(
        "auto_proxy_check", current_settings.get("auto_proxy_check", False)
    )
    periodic_kick_hours = body.get(
        "periodic_kick_hours", current_settings.get("periodic_kick_hours", 24)
    )
    retry_hours = body.get("retry_hours", current_settings["retry_hours"])
    scan_minutes = body.get("scan_interval_minutes", current_settings["scan_interval_seconds"] // 60)
    proxy_check_interval_minutes = body.get(
        "proxy_check_interval_minutes",
        current_settings.get("proxy_check_interval_minutes", 30),
    )
    proxy_check_sample_size = body.get(
        "proxy_check_sample_size", current_settings.get("proxy_check_sample_size", 50)
    )
    if not isinstance(auto_kick_devices, bool):
        return jsonify(error="自动踢设备开关格式无效"), 400
    if not isinstance(enabled, bool):
        return jsonify(error="自动重试开关格式无效"), 400
    if not isinstance(auto_proxy_check, bool):
        return jsonify(error="自动代理检测开关格式无效"), 400
    if (
        isinstance(periodic_kick_hours, bool)
        or not isinstance(periodic_kick_hours, int)
        or not 1 <= periodic_kick_hours <= 168
    ):
        return jsonify(error="周期踢设备默认间隔必须为 1 到 168 小时"), 400
    if isinstance(retry_hours, bool) or not isinstance(retry_hours, int) or not 1 <= retry_hours <= 168:
        return jsonify(error="失败等待时间必须为 1 到 168 小时"), 400
    if isinstance(scan_minutes, bool) or not isinstance(scan_minutes, int) or not 1 <= scan_minutes <= 1440:
        return jsonify(error="扫描周期必须为 1 到 1440 分钟"), 400
    if (
        isinstance(proxy_check_interval_minutes, bool)
        or not isinstance(proxy_check_interval_minutes, int)
        or not 1 <= proxy_check_interval_minutes <= 1440
    ):
        return jsonify(error="代理检测周期必须为 1 到 1440 分钟"), 400
    if (
        isinstance(proxy_check_sample_size, bool)
        or not isinstance(proxy_check_sample_size, int)
        or not 1 <= proxy_check_sample_size <= MAX_PROXY_SAMPLE_SIZE
    ):
        return jsonify(error=f"代理检测抽样数必须为 1 到 {MAX_PROXY_SAMPLE_SIZE} 条"), 400
    try:
        settings = store.save_automation_settings(
            {
                "auto_api_rotation": auto_api_rotation,
                "auto_kick_devices": auto_kick_devices,
                "auto_kick_retry": enabled,
                "auto_proxy_check": auto_proxy_check,
                "periodic_kick_hours": periodic_kick_hours,
                "retry_hours": retry_hours,
                "scan_interval_seconds": scan_minutes * 60,
                "proxy_check_interval_minutes": proxy_check_interval_minutes,
                "proxy_check_sample_size": proxy_check_sample_size,
            },
            current_admin(),
        )
        verified = store.load_automation_settings(strict=True)
        if any(verified.get(key) != value for key, value in settings.items() if key != "updated_at"):
            raise StoreError("保存结果未确认，请刷新核对后再操作")
    except StoreError as exc:
        return jsonify(error=str(exc)), 503
    return jsonify(
        ok=True,
        automation_revision=settings_revision(verified),
        automation={
            "auto_api_rotation": settings.get("auto_api_rotation", False),
            "auto_kick_devices": settings.get("auto_kick_devices", False),
            "auto_kick_retry": settings["auto_kick_retry"],
            "auto_proxy_check": settings.get("auto_proxy_check", False),
            "periodic_kick_hours": settings.get("periodic_kick_hours", 24),
            "retry_hours": settings["retry_hours"],
            "retry_interval_seconds": settings["scan_interval_seconds"],
            "proxy_check_interval_minutes": settings.get(
                "proxy_check_interval_minutes", 30
            ),
            "proxy_check_sample_size": settings.get("proxy_check_sample_size", 50),
        },
    )


def _update_import_job(job_id, **values):
    with IMPORT_JOBS_LOCK:
        if job_id in IMPORT_JOBS:
            IMPORT_JOBS[job_id].update(values)


def _run_import_job(job_id, zip_paths, actor, mode, two_fa):
    aggregate = {
        "files_total": len(zip_paths),
        "files_completed": 0,
        "total": 0,
        "succeeded": 0,
        "failed": 0,
        "results": [],
        "kick": {
            "enabled": False,
            "attempted": 0,
            "succeeded": 0,
            "failed": 0,
            "skipped": 0,
            "results": [],
        },
    }
    try:
        from account_import import import_account_archive

        for index, zip_path in enumerate(zip_paths, 1):
            filename = Path(zip_path).name
            _update_import_job(
                job_id,
                progress={"current": index, "total": len(zip_paths), "filename": filename},
            )
            try:
                result = asyncio.run(
                    import_account_archive(zip_path, actor, mode=mode, manual_two_fa=two_fa)
                )
                aggregate["total"] += result.get("total", 0)
                aggregate["succeeded"] += result.get("succeeded", 0)
                aggregate["failed"] += result.get("failed", 0)
                aggregate["results"].extend(
                    {"file": filename, **item} for item in result.get("results", [])
                )
            except Exception as exc:
                app.logger.exception("Web account import failed for %s", filename)
                aggregate["total"] += 1
                aggregate["failed"] += 1
                aggregate["results"].append(
                    {
                        "file": filename,
                        "source": filename,
                        "ok": False,
                        "message": str(exc)[:160] or type(exc).__name__,
                    }
                )
            finally:
                aggregate["files_completed"] = index
                _update_import_job(job_id, result=dict(aggregate))
        account_ids = [
            item.get("account_id")
            for item in aggregate["results"]
            if item.get("ok") and item.get("account_id")
        ]
        settings = store.load_automation_settings()
        aggregate["kick"]["enabled"] = settings.get("auto_kick_devices") is True
        if aggregate["kick"]["enabled"] and account_ids:
            from batch_service import run_kick

            _update_import_job(
                job_id,
                progress={
                    "current": len(zip_paths),
                    "total": len(zip_paths),
                    "filename": "正在自动踢除其他设备",
                    "phase": "kick_devices",
                },
            )
            kick_results = asyncio.run(run_kick(account_ids, actor, auto_retry=False))
            aggregate["kick"]["attempted"] = len(kick_results)
            aggregate["kick"]["succeeded"] = sum(1 for item in kick_results if item.get("ok"))
            aggregate["kick"]["failed"] = len(kick_results) - aggregate["kick"]["succeeded"]
            aggregate["kick"]["results"] = kick_results
        else:
            aggregate["kick"]["skipped"] = len(account_ids)
        _update_import_job(job_id, status="complete", result=aggregate)
    except Exception as exc:
        app.logger.exception("Web account import batch failed for job %s", job_id)
        _update_import_job(job_id, status="failed", error=str(exc)[:200] or type(exc).__name__)
    finally:
        for zip_path in zip_paths:
            try:
                os.remove(zip_path)
            except OSError:
                pass


@app.post("/api/accounts/import")
@login_required
def import_accounts_api():
    invalid = require_csrf()
    if invalid:
        return invalid
    uploads = [upload for upload in request.files.getlist("archive") if upload and upload.filename]
    if not uploads:
        return jsonify(error="请选择 ZIP 号包"), 400
    if any(not upload.filename.lower().endswith(".zip") for upload in uploads):
        return jsonify(error="只支持 ZIP 号包"), 400
    if len(uploads) > 50:
        return jsonify(error="一次最多选择 50 个 ZIP 号包"), 400
    mode = str(request.form.get("mode") or "from_json")
    if mode not in ("from_json", "no_2fa", "manual"):
        return jsonify(error="无效的 2FA 处理方式"), 400
    two_fa = request.form.get("two_fa") or ""
    if mode == "manual" and (len(two_fa) > 64 or re.search(r"[\x00-\x1f\x7f]", two_fa)):
        return jsonify(error="2FA 密码格式无效"), 400

    zip_paths = []
    current_zip_path = None
    total_size = 0
    try:
        for upload in uploads:
            handle = tempfile.NamedTemporaryFile(prefix="gafbot-upload-", suffix=".zip", delete=False)
            zip_path = handle.name
            current_zip_path = zip_path
            with handle:
                upload.save(handle)
            file_size = os.path.getsize(zip_path)
            if file_size > MAX_IMPORT_FILE_SIZE:
                raise ValueError("单个 ZIP 号包不能超过 50 MB")
            total_size += file_size
            zip_paths.append(zip_path)
            current_zip_path = None
        if total_size > MAX_IMPORT_TOTAL_SIZE:
            raise ValueError("一次导入的 ZIP 总大小不能超过 200 MB")
    except ValueError as exc:
        for zip_path in zip_paths:
            try:
                os.remove(zip_path)
            except OSError:
                pass
        if current_zip_path:
            try:
                os.remove(current_zip_path)
            except OSError:
                pass
        return jsonify(error=str(exc)), 413
    except Exception:
        for zip_path in zip_paths:
            try:
                os.remove(zip_path)
            except OSError:
                pass
        if current_zip_path:
            try:
                os.remove(current_zip_path)
            except OSError:
                pass
        raise

    job_id = secrets.token_urlsafe(12)
    actor = current_admin()
    with IMPORT_JOBS_LOCK:
        cutoff = time.time() - 3600
        expired = [key for key, value in IMPORT_JOBS.items() if value["created_at"] < cutoff]
        for key in expired:
            IMPORT_JOBS.pop(key, None)
        IMPORT_JOBS[job_id] = {
            "actor": actor,
            "status": "processing",
            "created_at": time.time(),
            "progress": {"current": 0, "total": len(zip_paths), "filename": ""},
        }
    threading.Thread(
        target=_run_import_job,
        args=(job_id, zip_paths, actor, mode, two_fa),
        daemon=True,
        name=f"account-import-{job_id[:6]}",
    ).start()
    store.audit(actor, "account.import_upload", job_id, {"mode": mode, "files": len(zip_paths)})
    return jsonify(ok=True, job_id=job_id), 202


@app.get("/api/accounts/import/<job_id>")
@login_required
def import_accounts_status_api(job_id):
    with IMPORT_JOBS_LOCK:
        job = dict(IMPORT_JOBS.get(job_id) or {})
    if not job or job.get("actor") != current_admin():
        return jsonify(error="导入任务不存在"), 404
    job.pop("actor", None)
    job.pop("created_at", None)
    return jsonify(job)


@app.post("/api/tools/account-jobs")
@login_required
def create_account_tool_job_api():
    invalid = require_csrf()
    if invalid:
        return invalid
    body = request.get_json(silent=True) or {}
    tool = body.get("tool")
    account_ids = body.get("account_ids")
    options = body.get("options") or {}
    if not isinstance(tool, str) or not isinstance(account_ids, list) or not isinstance(options, dict):
        return jsonify(error="账号工具参数无效"), 400
    try:
        from panel_tools import start_account_job

        job_id = start_account_job(current_admin(), tool, account_ids, options)
        return jsonify(ok=True, job_id=job_id), 202
    except ValueError as exc:
        return jsonify(error=str(exc)), 400


@app.post("/api/tools/file-jobs")
@login_required
def create_file_tool_job_api():
    invalid = require_csrf()
    if invalid:
        return invalid
    tool = str(request.form.get("tool") or "")
    try:
        options = json.loads(request.form.get("options") or "{}")
    except json.JSONDecodeError:
        return jsonify(error="文件工具参数无效"), 400
    if not isinstance(options, dict):
        return jsonify(error="文件工具参数无效"), 400
    source = str(request.form.get("source") or "upload")
    try:
        account_ids = json.loads(request.form.get("account_ids") or "[]")
    except json.JSONDecodeError:
        return jsonify(error="账号库参数无效"), 400
    if source not in {"upload", "account_library"} or not isinstance(account_ids, list):
        return jsonify(error="文件来源参数无效"), 400
    allowed_extensions = {
        "merge": {".zip"},
        "unpack": {".zip"},
        "session_to_tdata": {".zip"},
        "tdata_to_session": {".zip"},
        "regtime": {".zip"},
        "passkey_login": {".zip", ".passkey"},
        "check_ban": set(),
    }
    if tool not in allowed_extensions:
        return jsonify(error="不支持的文件工具"), 400
    uploads = [upload for upload in request.files.getlist("files") if upload and upload.filename]
    if source == "upload" and tool != "check_ban" and not uploads:
        return jsonify(error="请选择要处理的文件"), 400
    if source == "account_library" and uploads:
        return jsonify(error="账号库来源不能同时上传文件"), 400
    if tool == "check_ban" and (uploads or source != "upload"):
        return jsonify(error="号码筛 BAN 请直接输入手机号"), 400
    if len(uploads) > 50:
        return jsonify(error="一次最多上传 50 个文件"), 400
    if any(Path(upload.filename).suffix.lower() not in allowed_extensions[tool] for upload in uploads):
        return jsonify(error="上传文件类型不符合当前工具要求"), 400

    saved = []
    current_path = None
    total_size = 0
    try:
        for upload in uploads:
            suffix = Path(upload.filename).suffix.lower()
            handle = tempfile.NamedTemporaryFile(prefix="gafbot-tool-upload-", suffix=suffix, delete=False)
            current_path = handle.name
            with handle:
                upload.save(handle)
            size = os.path.getsize(current_path)
            if size > MAX_IMPORT_FILE_SIZE:
                raise ValueError("单个上传文件不能超过 50 MB")
            total_size += size
            saved.append({"path": current_path, "name": Path(upload.filename).name})
            current_path = None
        if total_size > MAX_IMPORT_TOTAL_SIZE:
            raise ValueError("上传文件总计不能超过 200 MB")
        from panel_tools import start_file_job

        job_id = start_file_job(
            current_admin(),
            tool,
            saved,
            options,
            source=source,
            account_ids=account_ids,
        )
        return jsonify(ok=True, job_id=job_id), 202
    except ValueError as exc:
        for item in saved:
            try:
                os.remove(item["path"])
            except OSError:
                pass
        if current_path:
            try:
                os.remove(current_path)
            except OSError:
                pass
        return jsonify(error=str(exc)), 413 if "MB" in str(exc) else 400
    except Exception:
        for item in saved:
            try:
                os.remove(item["path"])
            except OSError:
                pass
        if current_path:
            try:
                os.remove(current_path)
            except OSError:
                pass
        raise


@app.post("/api/tools/broadcast-jobs")
@login_required
def create_broadcast_job_api():
    invalid = require_csrf()
    if invalid:
        return invalid
    body = request.get_json(silent=True) or {}
    if body.get("confirmed") is not True:
        return jsonify(error="请确认发送广播"), 400
    try:
        from panel_tools import start_broadcast_job

        job_id = start_broadcast_job(
            current_admin(), body.get("audience"), body.get("message")
        )
        return jsonify(ok=True, job_id=job_id), 202
    except ValueError as exc:
        return jsonify(error=str(exc)), 400


@app.get("/api/tools/jobs/<job_id>")
@login_required
def tool_job_status_api(job_id):
    from panel_tools import job_for_actor

    job = job_for_actor(job_id, current_admin())
    if not job:
        return jsonify(error="工具任务不存在"), 404
    return jsonify(job)


@app.get("/api/tools/jobs/<job_id>/download")
@login_required
def tool_job_download_api(job_id):
    from panel_tools import artifact_for_actor

    artifact = artifact_for_actor(job_id, current_admin())
    if not artifact:
        return jsonify(error="任务产物不存在"), 404
    response = send_file(
        artifact["path"],
        mimetype=artifact.get("mimetype") or "application/octet-stream",
        as_attachment=True,
        download_name=artifact.get("filename") or "result.zip",
        max_age=0,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/proxies")
@login_required
def proxies_api():
    return jsonify(public_pool_snapshot(store))


@app.get("/api/proxies/automation")
@login_required
def proxy_automation_api():
    try:
        return jsonify(public_check_status(store))
    except Exception:
        return jsonify(error="自动检测状态暂时无法读取", status="unavailable"), 503


@app.delete("/api/proxies")
@login_required
def clear_proxies_api():
    invalid = require_csrf()
    if invalid:
        return invalid
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or body.get("confirm") != "all":
        return jsonify(error="请确认删除全部代理"), 400
    try:
        result = clear_proxy_pool(store, current_admin())
    except (ProxyPoolError, StoreError, OSError):
        return jsonify(error="代理池清空未完成，请刷新确认后重试"), 503
    return jsonify(ok=True, **result)


@app.post("/api/proxies/import")
@login_required
def import_proxies_api():
    invalid = require_csrf()
    if invalid:
        return invalid
    try:
        if request.mimetype == "multipart/form-data":
            sources = {}
            manual_text = request.form.get("proxies") or ""
            if manual_text.strip():
                sources["manual"] = manual_text
            uploads = [upload for upload in request.files.getlist("file") if upload.filename]
            if len(uploads) > MAX_PROXY_IMPORT_FILES:
                return jsonify(error=f"一次最多上传 {MAX_PROXY_IMPORT_FILES} 个 TXT 文件"), 400
            total_bytes = 0
            for index, upload in enumerate(uploads, start=1):
                if Path(upload.filename).suffix.lower() != ".txt":
                    return jsonify(error=f"第 {index} 个文件不是 TXT 文件"), 400
                content = upload.stream.read(min(MAX_PROXY_IMPORT_FILE_SIZE, MAX_PROXY_IMPORT_TOTAL_SIZE - total_bytes) + 1)
                if len(content) > MAX_PROXY_IMPORT_FILE_SIZE:
                    return jsonify(error=f"第 {index} 个 TXT 文件不能超过 5 MB"), 413
                total_bytes += len(content)
                if total_bytes > MAX_PROXY_IMPORT_TOTAL_SIZE:
                    return jsonify(error="TXT 文件总大小不能超过 20 MB"), 413
                try:
                    file_text = content.decode("utf-8-sig")
                except UnicodeDecodeError:
                    return jsonify(error=f"第 {index} 个 TXT 文件必须使用 UTF-8 编码"), 400
                if file_text.strip():
                    sources["file" if index == 1 else f"file_{index}"] = file_text
            result = import_proxy_sources(store, sources, current_admin())
        else:
            body = request.get_json(silent=True) or {}
            if not isinstance(body, dict):
                return jsonify(error="代理导入参数无效"), 400
            result = import_proxy_text(store, body.get("proxies"), current_admin())
    except ProxyPoolError as exc:
        return jsonify(error=str(exc)), 400
    return jsonify(result), 201


@app.post("/api/proxies/sample-test")
@login_required
def sample_test_proxies_api():
    invalid = require_csrf()
    if invalid:
        return invalid
    body = request.get_json(silent=True) or {}
    sample_size = body.get("sample_size", DEFAULT_PROXY_SAMPLE_SIZE)
    if type(sample_size) is not int or not 1 <= sample_size <= MAX_PROXY_SAMPLE_SIZE:
        return jsonify(error=f"抽样数量必须为 1-{MAX_PROXY_SAMPLE_SIZE} 的整数"), 400
    try:
        result = sample_test_and_prune(store, sample_size, current_admin())
    except ProxyPoolError as exc:
        return jsonify(error=str(exc)), 400
    except StoreError:
        return jsonify(error="代理池持久化失败"), 503
    return jsonify(result)


@app.patch("/api/proxies/<proxy_id>")
@login_required
def update_proxy_api(proxy_id):
    invalid = require_csrf()
    if invalid:
        return invalid
    if not re.fullmatch(r"[a-f0-9]{24}", proxy_id):
        return jsonify(error="Invalid proxy ID"), 400
    body = request.get_json(silent=True) or {}
    try:
        summary = set_proxy_enabled(store, proxy_id, body.get("enabled"), current_admin())
    except ProxyPoolError as exc:
        return jsonify(error=str(exc)), 400
    except KeyError:
        return jsonify(error="Proxy not found"), 404
    return jsonify(ok=True, summary=summary)


@app.delete("/api/proxies/<proxy_id>")
@login_required
def delete_proxy_api(proxy_id):
    invalid = require_csrf()
    if invalid:
        return invalid
    if not re.fullmatch(r"[a-f0-9]{24}", proxy_id):
        return jsonify(error="Invalid proxy ID"), 400
    if (request.get_json(silent=True) or {}).get("confirm") != proxy_id:
        return jsonify(error="Proxy confirmation does not match"), 400
    try:
        summary = delete_proxy(store, proxy_id, current_admin())
    except KeyError:
        return jsonify(error="Proxy not found"), 404
    return jsonify(ok=True, summary=summary)


def active_proxy_count():
    return pool_summary(load_pool(store))["active"]


@app.get("/api/stats")
@login_required
def stats_api():
    return jsonify(operations=store.operation_stats(), proxy_pool=active_proxy_count())


@app.get("/api/users")
@login_required
def users_api():
    users = list(store.load_users().values())
    users.sort(key=lambda value: int(value["id"]), reverse=True)
    return jsonify(items=users)


@app.patch("/api/users/<telegram_id>")
@login_required
def update_user_api(telegram_id):
    invalid = require_csrf()
    if invalid:
        return invalid
    if not telegram_id.isdigit():
        return jsonify(error="Invalid Telegram ID"), 400
    status = (request.get_json(silent=True) or {}).get("status")
    if status not in ("free", "vip"):
        return jsonify(error="Invalid status"), 400
    users = store.load_users()
    if telegram_id not in users:
        return jsonify(error="User not found"), 404
    users[telegram_id]["status"] = status
    store.save_users(users)
    store.audit(current_admin(), "user.status", telegram_id, {"status": status})
    return jsonify(ok=True)


@app.get("/api/audit")
@login_required
def audit_api():
    return jsonify(items=store.list_audit())


def api_credentials(config):
    return (
        int(config.get("app_id") or os.getenv("TELEGRAM_APP_ID")),
        config.get("app_hash") or os.getenv("TELEGRAM_APP_HASH"),
    )


def stored_two_fa(config):
    return next(
        (
            str(config.get(key))
            for key in ("two_fa", "twofa", "2fa", "2FA", "password")
            if config.get(key)
        ),
        None,
    )


def start_account_operation(account_id, operation, message):
    store.account_operation_start(account_id, operation, message)
    store.operation_start(operation, 1)


def complete_account_operation(account_id, operation, succeeded, message, detail=None):
    error = None
    try:
        store.account_operation_complete(
            account_id,
            operation,
            succeeded,
            message,
            {"source": "panel", **(detail or {})},
        )
    except Exception as exc:
        error = exc
    store.operation_complete(operation, succeeded)
    if error:
        raise error


@app.post("/api/accounts/login/start")
@login_required
def start_phone_login_api():
    invalid = require_csrf()
    if invalid:
        return invalid
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify(error="登录参数无效"), 400
    try:
        from panel_tools import start_phone_login

        login_kwargs = {}
        if "two_fa" in body:
            login_kwargs["two_fa"] = body.get("two_fa")
        job_id = start_phone_login(
            current_admin(),
            body.get("phone"),
            body.get("code_api_url"),
            **login_kwargs,
        )
        return jsonify(ok=True, job_id=job_id), 202
    except ValueError as exc:
        return jsonify(error=str(exc)), 400


@app.post("/api/accounts/login/batch")
@login_required
def start_phone_batch_login_api():
    invalid = require_csrf()
    if invalid:
        return invalid
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify(error="批量登录参数无效"), 400
    try:
        from panel_tools import start_phone_batch_login

        job_id = start_phone_batch_login(current_admin(), body.get("entries"))
        return jsonify(ok=True, job_id=job_id), 202
    except ValueError as exc:
        return jsonify(error=str(exc)), 400


@app.post("/api/accounts/login/probe-code-source")
@login_required
def probe_code_source_api():
    invalid = require_csrf()
    if invalid:
        return invalid
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify(error="探测参数无效"), 400
    try:
        from panel_tools import _validate_code_api_url
        from codefetch import probe_code_source

        code_api_url = _validate_code_api_url(body.get("code_api_url"))
        if not code_api_url:
            raise ValueError("请填写验证码 API 地址")
        result = asyncio.run(probe_code_source(code_api_url, timeout=8))
        store.audit(
            current_admin(),
            "panel.login.probe_code_source",
            "code_source",
            {
                "provider": result.get("provider"),
                "response_type": result.get("response_type"),
                "code_present": bool(result.get("code_present")),
            },
        )
        return jsonify(result)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except Exception:
        return jsonify(error="接码链接探测失败，请检查地址和网络连通性"), 502


@app.post("/api/accounts/login/<job_id>/submit")
@login_required
def submit_phone_login_api(job_id):
    invalid = require_csrf()
    if invalid:
        return invalid
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify(error="登录参数无效"), 400
    try:
        from panel_tools import submit_phone_login

        result = submit_phone_login(
            current_admin(),
            job_id,
            body.get("code"),
            body.get("two_fa"),
        )
        return jsonify(ok=True, **result), 202
    except ValueError as exc:
        return jsonify(error=str(exc)), 400


@app.post("/api/accounts/<account_id>/check")
@login_required
def check_account_api(account_id):
    invalid = require_csrf()
    if invalid:
        return invalid
    try:
        from shaihuo import check_session_alive

        with store.materialize_account(account_id) as (row, session_path, json_path):
            config = row["config"]
            status, reason, _, _ = asyncio.run(
                check_session_alive(
                    session_path,
                    json_path,
                    int(config.get("app_id") or os.getenv("TELEGRAM_APP_ID")),
                    config.get("app_hash") or os.getenv("TELEGRAM_APP_HASH"),
                )
            )
            try:
                refreshed = json.loads(Path(json_path).read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                refreshed = {}
            if isinstance(refreshed.get("premium"), bool):
                config["premium"] = refreshed["premium"]
                store.update_account_config(account_id, config, current_admin(), "account.check.config")
        store.update_account_status(account_id, status, reason, current_admin())
        return jsonify(ok=True, status=status, message=reason)
    except Exception as exc:
        app.logger.exception("Account check failed for %s", account_id)
        return jsonify(error=f"Check failed: {type(exc).__name__}"), 500


@app.post("/api/accounts/<account_id>/kick")
@login_required
def kick_account_api(account_id):
    invalid = require_csrf()
    if invalid:
        return invalid
    body = request.get_json(silent=True) or {}
    if body.get("confirm") != account_id:
        return jsonify(error="Confirmation did not match the account ID"), 400
    started = False
    finished = False
    try:
        from tishebei import check_session_kick

        start_account_operation(account_id, "kick_devices", "正在踢除其他设备")
        started = True
        with store.materialize_account(account_id) as (row, session_path, json_path):
            config = row["config"]
            api_id, api_hash = api_credentials(config)
            result = asyncio.run(
                check_session_kick(
                    session_path,
                    json_path,
                    api_id,
                    api_hash,
                )
            )
        if result.get("phone"):
            config["phone"] = result["phone"]
            store.update_account_config(
                account_id, config, current_admin(), "account.kick_devices.config"
            )
        success = result.get("status") == "success"
        message = result.get("message") or "踢设备操作已完成"
        finished = True
        complete_account_operation(
            account_id,
            "kick_devices",
            success,
            message,
            {"result_status": result.get("status")},
        )
        store.update_account_status(
            account_id,
            "alive" if success else "warning",
            message,
            current_admin(),
            "account.kick_devices",
        )
        return jsonify(ok=success, message=message)
    except Exception as exc:
        if started and not finished:
            finished = True
            try:
                complete_account_operation(
                    account_id,
                    "kick_devices",
                    False,
                    f"踢设备失败：{type(exc).__name__}",
                )
            except Exception:
                app.logger.exception("Unable to persist kick result for %s", account_id)
        app.logger.exception("Device kick failed for %s", account_id)
        return jsonify(error=f"Operation failed: {type(exc).__name__}"), 500


@app.post("/api/accounts/<account_id>/two-fa")
@login_required
def two_fa_account_api(account_id):
    invalid = require_csrf()
    if invalid:
        return invalid
    body = request.get_json(silent=True) or {}
    if body.get("confirm") != account_id:
        return jsonify(error="Confirmation did not match the account ID"), 400
    new_two_fa = body.get("new_two_fa")
    old_two_fa = body.get("old_two_fa")
    if not isinstance(new_two_fa, str) or not new_two_fa.strip():
        return jsonify(error="请输入新的 2FA 密码"), 400
    if len(new_two_fa) > 256 or "\n" in new_two_fa or "\r" in new_two_fa:
        return jsonify(error="2FA 密码格式无效"), 400
    if old_two_fa is not None and not isinstance(old_two_fa, str):
        return jsonify(error="旧 2FA 密码格式无效"), 400
    old_two_fa = old_two_fa or None
    started = False
    finished = False
    try:
        from xiugai2fa import check_session_2fa

        start_account_operation(account_id, "two_fa", "正在修改 2FA")
        started = True
        with store.materialize_account(account_id) as (row, session_path, json_path):
            config = row["config"]
            api_id, api_hash = api_credentials(config)
            result = asyncio.run(
                check_session_2fa(
                    session_path,
                    json_path,
                    api_id,
                    api_hash,
                    old_2fa=old_two_fa,
                    new_2fa=new_two_fa,
                    mode="manual" if old_two_fa else "auto",
                )
            )
        success = result.get("status") in ("success", "reset_success")
        message = result.get("message") or "2FA 操作已完成"
        if result.get("phone"):
            config["phone"] = result["phone"]
        if success:
            stored_value = result.get("new_2fa_set") or ""
            for key in ("two_fa", "twofa", "2fa", "2FA", "password"):
                config[key] = stored_value
        if success or result.get("phone"):
            store.update_account_config(
                account_id, config, current_admin(), "account.two_fa.config"
            )
        finished = True
        complete_account_operation(
            account_id,
            "two_fa",
            success,
            message,
            {"result_status": result.get("status")},
        )
        store.update_account_status(
            account_id,
            "alive" if success else "warning",
            message,
            current_admin(),
            "account.two_fa",
        )
        return jsonify(ok=success, message=message)
    except Exception as exc:
        if started and not finished:
            finished = True
            try:
                complete_account_operation(
                    account_id,
                    "two_fa",
                    False,
                    f"修改 2FA 失败：{type(exc).__name__}",
                )
            except Exception:
                app.logger.exception("Unable to persist 2FA result for %s", account_id)
        app.logger.exception("2FA update failed for %s", account_id)
        return jsonify(error=f"Operation failed: {type(exc).__name__}"), 500


@app.post("/api/accounts/<account_id>/prevent-recovery")
@login_required
def prevent_recovery_account_api(account_id):
    invalid = require_csrf()
    if invalid:
        return invalid
    body = request.get_json(silent=True) or {}
    if body.get("confirm") != account_id:
        return jsonify(error="Confirmation did not match the account ID"), 400
    supplied_two_fa = body.get("two_fa")
    if supplied_two_fa is not None and not isinstance(supplied_two_fa, str):
        return jsonify(error="2FA 密码格式无效"), 400
    if isinstance(supplied_two_fa, str) and (len(supplied_two_fa) > 256 or "\n" in supplied_two_fa or "\r" in supplied_two_fa):
        return jsonify(error="2FA 密码格式无效"), 400
    started = False
    finished = False
    try:
        from fangzhaohui import process_single_account

        start_account_operation(account_id, "prevent_recovery", "正在生成并切换新会话")
        started = True
        with store.materialize_account(account_id) as (row, session_path, json_path):
            config = row["config"]
            result = asyncio.run(
                process_single_account(
                    session_path,
                    json_path,
                    supplied_two_fa or stored_two_fa(config),
                    current_admin(),
                    account_id,
                    output_dir=str(Path(session_path).parent),
                )
            )
            success = result.get("status") == "success"
            message = result.get("message") or "防找回操作已完成"
            if success:
                new_session_path = result.get("new_session_path")
                new_json_path = result.get("new_json_path")
                if not new_session_path or not new_json_path:
                    raise StoreError("Recovery operation did not return new account material")
                new_config = json.loads(Path(new_json_path).read_text(encoding="utf-8"))
                store.replace_account_material(
                    account_id, new_session_path, new_config, current_admin()
                )
        finished = True
        complete_account_operation(
            account_id,
            "prevent_recovery",
            success,
            message,
            {"result_status": result.get("status")},
        )
        store.update_account_status(
            account_id,
            "alive" if success else "warning",
            message,
            current_admin(),
            "account.prevent_recovery",
        )
        return jsonify(ok=success, message=message)
    except Exception as exc:
        if started and not finished:
            finished = True
            try:
                complete_account_operation(
                    account_id,
                    "prevent_recovery",
                    False,
                    f"防找回失败：{type(exc).__name__}",
                )
            except Exception:
                app.logger.exception("Unable to persist recovery result for %s", account_id)
        app.logger.exception("Recovery prevention failed for %s", account_id)
        return jsonify(error=f"Operation failed: {type(exc).__name__}"), 500


@app.post("/api/accounts/<account_id>/okpay-balance")
@login_required
def okpay_balance_account_api(account_id):
    invalid = require_csrf()
    if invalid:
        return invalid
    started = False
    finished = False
    try:
        from okpay_balance import check_okpay_balance

        start_account_operation(account_id, "okpay_balance", "正在查询 OKPay 余额")
        started = True
        with store.materialize_account(account_id) as (row, session_path, _json_path):
            config = row["config"]
            api_id, api_hash = api_credentials(config)
            result = asyncio.run(
                check_okpay_balance(
                    session_path,
                    config,
                    api_id,
                    api_hash,
                    wait=float(os.getenv("OKPAY_BALANCE_WAIT_SECONDS", "4")),
                )
            )
        if result.get("phone"):
            config["phone"] = result["phone"]
            store.update_account_config(
                account_id, config, current_admin(), "account.okpay_balance.config"
            )
        success = result.get("status") == "success"
        message = result.get("message") or "OKPay 余额查询已完成"
        balances = result.get("balances") or {}
        finished = True
        complete_account_operation(
            account_id,
            "okpay_balance",
            success,
            message,
            {
                "result_status": result.get("status"),
                "bot": result.get("bot") or "Okpay",
                "balances": balances,
            },
        )
        return jsonify(
            ok=success,
            status=result.get("status"),
            message=message,
            balances=balances,
        )
    except Exception as exc:
        if started and not finished:
            finished = True
            try:
                complete_account_operation(
                    account_id,
                    "okpay_balance",
                    False,
                    f"OKPay 余额查询失败：{type(exc).__name__}",
                )
            except Exception:
                app.logger.exception(
                    "Unable to persist OKPay result for %s", account_id
                )
        app.logger.exception("OKPay balance check failed for %s", account_id)
        return jsonify(error=f"Operation failed: {type(exc).__name__}"), 500


@app.post("/api/accounts/<account_id>/rotate-link")
@login_required
def rotate_link_api(account_id):
    invalid = require_csrf()
    if invalid:
        return invalid
    try:
        token, expires_at = store.rotate_account_token(account_id, current_admin())
        base = PUBLIC_BASE_URL or request.url_root.rstrip("/")
        return jsonify(
            ok=True,
            url=f"{base}/getcode?id={account_id}&token={token}",
            expires_at=expires_at,
        )
    except StoreError as exc:
        return jsonify(error=str(exc)), 404


@app.post("/api/accounts/<account_id>/current-link")
@login_required
def current_link_api(account_id):
    invalid = require_csrf()
    if invalid:
        return invalid
    try:
        token, expires_at = store.current_account_token(account_id, current_admin())
        base = PUBLIC_BASE_URL or request.url_root.rstrip("/")
        return jsonify(
            ok=True,
            url=f"{base}/getcode?id={account_id}&token={token}",
            expires_at=expires_at,
        )
    except StoreError as exc:
        return jsonify(error=str(exc)), 404


@app.delete("/api/accounts/<account_id>")
@login_required
def delete_account_api(account_id):
    invalid = require_csrf()
    if invalid:
        return invalid
    if (request.get_json(silent=True) or {}).get("confirm") != account_id:
        return jsonify(error="Confirmation did not match the account ID"), 400
    try:
        store.delete_account(account_id, current_admin())
        return jsonify(ok=True)
    except StoreError as exc:
        return jsonify(error=str(exc)), 404


async def _latest_telegram_code(session_bytes, config):
    import sqlite3
    from telethon import TelegramClient
    from telethon.crypto import AuthKey
    from telethon.sessions import StringSession
    from code_relay.app import message_code

    api_id = int(config.get("app_id") or os.getenv("TELEGRAM_APP_ID"))
    api_hash = config.get("app_hash") or os.getenv("TELEGRAM_APP_HASH")
    # Read the saved SQLite session in memory; code requests create no local files.
    db = sqlite3.connect(":memory:")
    try:
        db.deserialize(session_bytes)
        rows = db.execute("SELECT dc_id, server_address, port, auth_key FROM sessions").fetchall()
        if len(rows) != 1:
            raise ValueError("invalid_session")
        dc, address, port, key = rows[0]
    finally:
        db.close()
    memory_session = StringSession()
    memory_session.set_dc(dc, address, port)
    memory_session.auth_key = AuthKey(data=key)
    client = TelegramClient(
        memory_session,
        api_id,
        api_hash,
        device_model=config.get("device_model"),
        app_version=config.get("app_version"),
        system_lang_code=config.get("system_lang_code") or "en",
        receive_updates=False, timeout=10, connection_retries=1,
        request_retries=0, flood_sleep_threshold=0, auto_reconnect=False,
    )
    try:
        await client.connect()
        me = await client.get_me()
        if not me or (config.get("user_id") and int(config["user_id"]) != me.id):
            return {"status": "session_unavailable", "code": None, "received_at": None}
        messages = await client.get_messages(777000, limit=8)
        for message in messages:
            result = message_code(message, datetime.now(timezone.utc))
            if result:
                return result
        return {"status": "waiting", "code": None, "received_at": None}
    finally:
        await client.disconnect()


@app.get("/getcode")
def get_code():
    account_id = request.args.get("id", "")
    token = request.args.get("token", "")
    as_json = request.args.get("format") == "json" or request.accept_mimetypes.best == "application/json"

    def respond(data, status):
        if as_json:
            return jsonify(data), status
        return render_template("code.html", result=data), status

    try:
        if (not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", account_id) or not 32 <= len(token) <= 128
                or not store.verify_account_token(account_id, token)):
            return respond({"ok": False, "status": "invalid_link", "code": None}, 404)
        with CODE_LOCKS_GUARD:
            lock = CODE_LOCKS.setdefault(account_id, threading.Lock())
        if not lock.acquire(blocking=False):
            response, status = respond({"ok": False, "status": "busy", "code": None}, 429)
            if hasattr(response, "headers"):
                response.headers["Retry-After"] = "3"
            return response, status
        try:
            row = store.get_account(account_id)
            cache_key = (row["session_object"], row.get("updated_at"))
            cached_key, cached_at, data = CODE_CACHE.get(account_id, (None, 0, None))
            if data and data.get("code_expires_at", float("inf")) <= time.time():
                data = None
            if not data or cached_key != cache_key or time.monotonic() - cached_at >= 8:
                encrypted = store._storage_request("GET", row["session_object"])
                data = asyncio.run(asyncio.wait_for(
                    _latest_telegram_code(store.fernet.decrypt(encrypted), row["config"]), timeout=35))
                CODE_CACHE[account_id] = (cache_key, time.monotonic(), data)
            success = data["status"] in {"waiting", "ready"}
            return respond({"ok": success, "phone": row["config"].get("phone"), **data}, 200 if success else 503)
        finally:
            lock.release()
    except Exception as exc:
        app.logger.warning("Code lookup failed for %s: %s", account_id, type(exc).__name__)
        from telethon.errors import AuthKeyDuplicatedError, AuthKeyUnregisteredError, SessionRevokedError, UserDeactivatedError
        state = "session_unavailable" if isinstance(exc, (AuthKeyDuplicatedError, AuthKeyUnregisteredError, SessionRevokedError, UserDeactivatedError)) else "temporarily_unavailable"
        return respond({"ok": False, "status": state, "code": None}, 503)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "7788")), debug=False)

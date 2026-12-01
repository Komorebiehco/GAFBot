import concurrent.futures
import errno
import hashlib
import os
import random
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import requests


MAX_PROXY_LINES = 20_000
DEFAULT_PROXY_SAMPLE_SIZE = 10
MAX_PROXY_SAMPLE_SIZE = 50
PROXY_TEST_ATTEMPTS = 2
PROXY_TEST_TIMEOUT_SECONDS = 6
PROXY_TEST_WORKERS = 10
PROXY_TEST_URL = "https://api.telegram.org/"
NO_EXPIRY_TIMESTAMP = 4_102_444_800
RUNTIME_PROXY_FILE = Path(
    os.getenv("PROXY_FILE") or Path(__file__).with_name("proxy.txt")
)
_POOL_LOCK = threading.RLock()


class ProxyPoolError(ValueError):
    pass


@contextmanager
def pool_write_lock(path=None):
    # Panel and bot share this file; a thread lock alone cannot serialize them.
    target = Path(path or RUNTIME_PROXY_FILE)
    target.parent.mkdir(parents=True, exist_ok=True)
    with _POOL_LOCK, target.with_name(f".{target.name}.lock").open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            def acquire():
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

            def release():
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            def acquire():
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

            def release():
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

        deadline = time.monotonic() + 30
        while True:
            try:
                acquire()
                break
            except OSError as exc:
                if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                    raise
                if time.monotonic() >= deadline:
                    raise ProxyPoolError("Proxy pool is busy; please retry") from None
                time.sleep(0.05)
        try:
            yield
        finally:
            release()


def _iso_now():
    return datetime.now(timezone.utc).isoformat()


def _proxy_id(scheme, host, port, username, password):
    canonical = "\0".join((scheme, host.lower(), str(port), username, password))
    return hashlib.sha256(canonical.encode()).hexdigest()[:24]


def _validate_parts(scheme, host, port, username, password, expires_at=None):
    scheme = str(scheme or "").lower()
    host = str(host or "").strip()
    username = str(username or "")
    password = str(password or "")
    if scheme != "http":
        raise ProxyPoolError("Only HTTP proxies are supported")
    if (
        not host
        or len(host) > 255
        or any(char in host for char in ":\r\n")
        or any(char.isspace() for char in host)
    ):
        raise ProxyPoolError("Invalid proxy host")
    try:
        port = int(port)
    except (TypeError, ValueError) as exc:
        raise ProxyPoolError("Invalid proxy port") from exc
    if not 1 <= port <= 65535:
        raise ProxyPoolError("Invalid proxy port")
    if not username or not password or len(username) > 512 or len(password) > 512:
        raise ProxyPoolError("Proxy credentials are required")
    if any(char in username for char in ":\r\n") or any(
        char in password for char in ":\r\n"
    ):
        raise ProxyPoolError("Proxy credentials contain unsupported characters")
    if expires_at is not None:
        try:
            expires_at = int(expires_at)
        except (TypeError, ValueError) as exc:
            raise ProxyPoolError("Invalid proxy expiry") from exc
        if expires_at <= 0:
            raise ProxyPoolError("Invalid proxy expiry")
    return scheme, host, port, username, password, expires_at


def parse_proxy_line(raw_line):
    text = str(raw_line or "").strip()
    if not text or text.startswith("#"):
        return None
    if len(text) > 4096:
        raise ProxyPoolError("Proxy line is too long")

    scheme_less_url = "://" not in text and text.count(":") == 2 and "@" in text
    if "://" in text or scheme_less_url:
        parsed = urlsplit(text if not scheme_less_url else f"http://{text}")
        try:
            port = parsed.port
        except ValueError as exc:
            raise ProxyPoolError("Invalid proxy port") from exc
        if parsed.query or parsed.fragment or not parsed.hostname:
            raise ProxyPoolError("Invalid proxy URL")
        scheme, host, port, username, password, expires_at = _validate_parts(
            parsed.scheme,
            parsed.hostname,
            port,
            unquote(parsed.username or ""),
            unquote(parsed.password or ""),
        )
    else:
        parts = text.split(":")
        if len(parts) != 5:
            raise ProxyPoolError("Expected a proxy URL or five-field proxy entry")
        scheme, host, port, username, password, expires_at = _validate_parts(
            "http", parts[0], parts[1], parts[2], parts[3], parts[4]
        )

    return {
        "id": _proxy_id(scheme, host, port, username, password),
        "scheme": scheme,
        "host": host,
        "port": port,
        "username": username,
        "password": password,
        "expires_at": expires_at,
        "enabled": True,
    }


def _normalize_item(value):
    if not isinstance(value, dict):
        raise ProxyPoolError("Invalid proxy item")
    scheme, host, port, username, password, expires_at = _validate_parts(
        value.get("scheme", "http"),
        value.get("host"),
        value.get("port"),
        value.get("username"),
        value.get("password"),
        value.get("expires_at"),
    )
    return {
        "id": _proxy_id(scheme, host, port, username, password),
        "scheme": scheme,
        "host": host,
        "port": port,
        "username": username,
        "password": password,
        "expires_at": expires_at,
        "enabled": value.get("enabled") is not False,
        "created_at": value.get("created_at") or _iso_now(),
    }


def normalize_pool(value):
    source = value if isinstance(value, dict) else {}
    items = []
    seen = set()
    for raw_item in source.get("items", []):
        try:
            item = _normalize_item(raw_item)
        except ProxyPoolError:
            continue
        if item["id"] in seen:
            continue
        seen.add(item["id"])
        items.append(item)
    return {
        "version": 1,
        "updated_at": source.get("updated_at"),
        "items": items,
    }


def load_pool(store):
    return normalize_pool(store.load_proxy_pool())


def _is_expired(item, now=None):
    expires_at = item.get("expires_at")
    return expires_at is not None and expires_at <= int(now or time.time())


def _runtime_lines(pool, now=None):
    now = int(now or time.time())
    lines = []
    for item in pool["items"]:
        if not item.get("enabled", True) or _is_expired(item, now):
            continue
        expiry = item.get("expires_at") or NO_EXPIRY_TIMESTAMP
        lines.append(
            f'{item["host"]}:{item["port"]}:{item["username"]}:{item["password"]}:{expiry}'
        )
    return lines


def materialize_runtime_proxy_file(pool, path=None):
    target = Path(path or RUNTIME_PROXY_FILE)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    lines = _runtime_lines(pool)
    payload = "\n".join(lines)
    if payload:
        payload += "\n"
    temporary.write_text(payload, encoding="utf-8", newline="\n")
    os.replace(temporary, target)
    return len(lines)


def restore_runtime_proxy_file(store, path=None):
    with pool_write_lock(path):
        pool = load_pool(store)
        materialize_runtime_proxy_file(pool, path)
        return pool_summary(pool)


def _save_pool(store, pool, actor, action, detail, path=None):
    pool["updated_at"] = _iso_now()
    store.save_proxy_pool(pool, actor=actor, action=action, detail=detail)
    materialize_runtime_proxy_file(pool, path)
    return pool


def import_proxy_sources(store, sources, actor=None, path=None):
    if not isinstance(sources, dict):
        raise ProxyPoolError("Proxy sources are required")
    prepared = []
    for source_name, text in sources.items():
        if not isinstance(source_name, str) or not isinstance(text, str):
            raise ProxyPoolError("Proxy text is required")
        raw_lines = text.splitlines()
        candidate_lines = [
            line for line in raw_lines if line.strip() and not line.lstrip().startswith("#")
        ]
        if not candidate_lines:
            continue
        if len(candidate_lines) > MAX_PROXY_LINES:
            raise ProxyPoolError(
                f"A maximum of {MAX_PROXY_LINES} proxy entries can be imported per source"
            )
        prepared.append((source_name, raw_lines, len(candidate_lines)))
    if not prepared:
        raise ProxyPoolError("No proxy entries were provided")

    with pool_write_lock(path):
        pool = load_pool(store)
        existing = {item["id"]: item for item in pool["items"]}
        total_added = 0
        total_duplicates = 0
        total_invalid = 0
        source_results = {}
        for source_name, raw_lines, submitted in prepared:
            added = 0
            duplicates = 0
            invalid_lines = []
            for line_number, raw_line in enumerate(raw_lines, start=1):
                if not raw_line.strip() or raw_line.lstrip().startswith("#"):
                    continue
                try:
                    item = parse_proxy_line(raw_line)
                except ProxyPoolError:
                    invalid_lines.append(line_number)
                    continue
                if item["id"] in existing:
                    duplicates += 1
                    continue
                item["created_at"] = _iso_now()
                existing[item["id"]] = item
                pool["items"].append(item)
                added += 1
            source_results[source_name] = {
                "submitted": submitted,
                "added": added,
                "duplicates": duplicates,
                "invalid": len(invalid_lines),
                "invalid_lines": invalid_lines[:20],
            }
            total_added += added
            total_duplicates += duplicates
            total_invalid += len(invalid_lines)

        if not total_added and total_invalid and not total_duplicates:
            raise ProxyPoolError("No valid proxy entries were found")
        detail = {
            "submitted": sum(item[2] for item in prepared),
            "added": total_added,
            "duplicates": total_duplicates,
            "invalid": total_invalid,
            "sources": {
                name: {
                    key: value
                    for key, value in result.items()
                    if key != "invalid_lines"
                }
                for name, result in source_results.items()
            },
        }
        _save_pool(store, pool, actor, "proxy.pool.import", detail, path)
        return {
            **detail,
            "source_results": source_results,
            "summary": pool_summary(pool),
        }


def import_proxy_text(store, text, actor=None, path=None):
    result = import_proxy_sources(store, {"text": text}, actor, path)
    return {
        **result,
        "invalid_lines": result["source_results"]["text"]["invalid_lines"],
    }


def set_proxy_enabled(store, proxy_id, enabled, actor=None, path=None):
    if not isinstance(enabled, bool):
        raise ProxyPoolError("Enabled must be a boolean")
    with pool_write_lock(path):
        pool = load_pool(store)
        item = next((item for item in pool["items"] if item["id"] == proxy_id), None)
        if not item:
            raise KeyError(proxy_id)
        item["enabled"] = enabled
        _save_pool(
            store,
            pool,
            actor,
            "proxy.pool.toggle",
            {"proxy_id": proxy_id, "enabled": enabled},
            path,
        )
        return pool_summary(pool)


def delete_proxy(store, proxy_id, actor=None, path=None):
    with pool_write_lock(path):
        pool = load_pool(store)
        original_count = len(pool["items"])
        pool["items"] = [item for item in pool["items"] if item["id"] != proxy_id]
        if len(pool["items"]) == original_count:
            raise KeyError(proxy_id)
        _save_pool(
            store,
            pool,
            actor,
            "proxy.pool.delete",
            {"proxy_id": proxy_id},
            path,
        )
        return pool_summary(pool)


def clear_proxy_pool(store, actor=None, path=None):
    with pool_write_lock(path):
        pool = normalize_pool(store.load_proxy_pool(strict=True))
        deleted = len(pool["items"])
        pool["items"] = []
        _save_pool(store, pool, actor, "proxy.pool.clear", {"deleted": deleted}, path)
        return {"deleted": deleted, "summary": pool_summary(pool)}


def _proxy_request_url(item):
    username = quote(item["username"], safe="")
    password = quote(item["password"], safe="")
    return f'{item["scheme"]}://{username}:{password}@{item["host"]}:{item["port"]}'


def _probe_proxy(item, timeout=PROXY_TEST_TIMEOUT_SECONDS):
    proxy_url = _proxy_request_url(item)
    session = requests.Session()
    session.trust_env = False
    response = None
    started = time.monotonic()
    try:
        response = session.get(
            PROXY_TEST_URL,
            proxies={"http": proxy_url, "https": proxy_url},
            timeout=(timeout, timeout),
            allow_redirects=False,
            stream=True,
        )
        return {"connected": 200 <= response.status_code < 400, "latency_ms": round((time.monotonic() - started) * 1000)}
    finally:
        if response is not None:
            response.close()
        session.close()


def probe_direct_connection():
    """Control probe prevents a destination/network outage from emptying the pool."""
    try:
        with requests.Session() as session:
            session.trust_env = False
            with session.get(PROXY_TEST_URL, timeout=(6, 6), allow_redirects=False, stream=True) as response:
                return 200 <= response.status_code < 400
    except requests.RequestException:
        return False


def _probe_proxy_with_retries(item, tester=None):
    last_error = "ConnectionFailed"
    for attempt in range(1, PROXY_TEST_ATTEMPTS + 1):
        try:
            result = tester(item) if tester else _probe_proxy(item)
            if isinstance(result, dict):
                connected = result.get("connected") is True
                latency_ms = result.get("latency_ms")
            else:
                connected = bool(result)
                latency_ms = None
            if connected:
                return {
                    "connected": True,
                    "attempts": attempt,
                    "latency_ms": latency_ms,
                    "error": None,
                }
        except requests.RequestException as exc:
            last_error = type(exc).__name__
        else:
            last_error = "ConnectionFailed"
    return {
        "connected": False,
        "attempts": PROXY_TEST_ATTEMPTS,
        "latency_ms": None,
        "error": last_error,
    }


def sample_test_and_prune(
    store,
    sample_size=DEFAULT_PROXY_SAMPLE_SIZE,
    actor=None,
    path=None,
    tester=None,
    rng=None,
    prune_on_full_failure=True,
    control_tester=None,
    strict=False,
):
    if type(sample_size) is not int or not 1 <= sample_size <= MAX_PROXY_SAMPLE_SIZE:
        raise ProxyPoolError(f"Sample size must be between 1 and {MAX_PROXY_SAMPLE_SIZE}")

    with pool_write_lock(path):
        initial_pool = normalize_pool(store.load_proxy_pool(strict=True)) if strict else load_pool(store)
        now = int(time.time())
        candidates = [
            item
            for item in initial_pool["items"]
            if item.get("enabled", True) and not _is_expired(item, now)
        ]

    selected_count = min(sample_size, len(candidates))
    selected = list((rng or random).sample(candidates, selected_count)) if selected_count else []
    if selected:
        workers = min(PROXY_TEST_WORKERS, len(selected))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
            probe_results = list(executor.map(lambda item: _probe_proxy_with_retries(item, tester), selected))
    else:
        probe_results = []

    results = []
    failed_ids = set()
    for item, probe in zip(selected, probe_results):
        if not probe["connected"]:
            failed_ids.add(item["id"])
        results.append(
            {
                "id": item["id"],
                "endpoint": f'{_masked_host(item["host"])}:{item["port"]}',
                **probe,
            }
        )

    full_failure_protected = (
        not prune_on_full_failure
        and len(results) > 0
        and len(failed_ids) == len(results)
    )
    control_connected = None
    if full_failure_protected and control_tester is not None:
        control_connected = control_tester() is True
        full_failure_protected = not control_connected
    deletable_ids = set() if full_failure_protected else failed_ids

    with pool_write_lock(path):
        latest_pool = normalize_pool(store.load_proxy_pool(strict=True)) if strict else load_pool(store)
        sampled_versions = {item["id"]: item.get("created_at") for item in selected}
        existing_ids = {item["id"] for item in latest_pool["items"]
                        if item.get("enabled", True) and item.get("created_at") == sampled_versions.get(item["id"])}
        deleted_ids = sorted(deletable_ids & existing_ids)
        if deleted_ids:
            deleted_id_set = set(deleted_ids)
            latest_pool["items"] = [
                item for item in latest_pool["items"] if item["id"] not in deleted_id_set
            ]
            _save_pool(
                store,
                latest_pool,
                actor,
                "proxy.pool.sample_test",
                {
                    "sampled": len(results),
                    "connected": sum(1 for result in results if result["connected"]),
                    "failed": len(failed_ids),
                    "deleted": len(deleted_ids),
                    "failed_ids": sorted(failed_ids),
                },
                path,
            )

    connected = sum(1 for result in results if result["connected"])
    return {
        "sampled": len(results),
        "connected": connected,
        "failed": len(results) - connected,
        "deleted": len(deleted_ids),
        "full_failure_protected": full_failure_protected,
        "control_connected": control_connected,
        "results": results,
        "summary": pool_summary(latest_pool),
        "tested_at": _iso_now(),
    }


def _masked_host(host):
    parts = host.split(".")
    if len(parts) == 4 and all(part.isdigit() for part in parts):
        return f"{parts[0]}.{parts[1]}.*.*"
    labels = host.split(".")
    if len(labels) > 1:
        first = labels[0]
        labels[0] = f"{first[:1]}***" if first else "***"
        return ".".join(labels)
    return f"{host[:1]}***" if host else "***"


def pool_summary(pool):
    now = int(time.time())
    active = 0
    disabled = 0
    expired = 0
    for item in pool["items"]:
        if not item.get("enabled", True):
            disabled += 1
        elif _is_expired(item, now):
            expired += 1
        else:
            active += 1
    return {
        "total": len(pool["items"]),
        "active": active,
        "disabled": disabled,
        "expired": expired,
        "updated_at": pool.get("updated_at"),
    }


def public_pool_snapshot(store):
    pool = load_pool(store)
    now = int(time.time())
    items = []
    for item in pool["items"]:
        expired = _is_expired(item, now)
        status = "disabled" if not item.get("enabled", True) else "expired" if expired else "active"
        items.append(
            {
                "id": item["id"],
                "endpoint": f'{_masked_host(item["host"])}:{item["port"]}',
                "scheme": item["scheme"],
                "expires_at": item.get("expires_at"),
                "enabled": item.get("enabled", True),
                "status": status,
                "created_at": item.get("created_at"),
            }
        )
    return {"items": items, "summary": pool_summary(pool)}

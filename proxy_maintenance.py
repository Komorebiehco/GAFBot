"""Durable proxy checks independent of Telegram Bot polling."""
import json
import signal
import threading
import time

from proxy_pool import probe_direct_connection, sample_test_and_prune
from supabase_store import store

SCAN_SECONDS = 60
RUN_GRACE_SECONDS = 300


def next_check_at(settings, state):
    if settings.get("auto_proxy_check") is not True:
        return None
    if state.get("status") == "running":
        return float(state.get("started_at", 0)) + RUN_GRACE_SECONDS
    if state.get("status") in {"error", "protected"}:
        return float(state.get("finished_at", 0)) + SCAN_SECONDS
    if state.get("status") == "completed":
        interval = max(60, int(settings.get("proxy_check_interval_minutes", 30)) * 60)
        return float(state.get("finished_at", 0)) + interval
    return 0


def public_check_status(storage):
    settings = storage.load_automation_settings(strict=True)
    saved = storage.load_proxy_check_state()
    enabled = settings.get("auto_proxy_check") is True
    due = next_check_at(settings, saved)
    status = saved.get("status", "pending") if enabled else "disabled"
    if enabled and status == "disabled":
        status = "pending"
    if enabled and due and time.time() > due + 120:
        status = "overdue"
    return {
        "enabled": enabled, "status": status,
        "interval_minutes": settings.get("proxy_check_interval_minutes", 30),
        "sample_size": settings.get("proxy_check_sample_size", 50),
        "next_check_at": due, "started_at": saved.get("started_at"),
        "finished_at": saved.get("finished_at"), "last_result": saved.get("last_result"),
        "error_type": saved.get("error_type"),
    }


def run_tick(storage, clock=time.time, checker=sample_test_and_prune):
    state = {}
    try:
        storage.require_configured()
        settings = storage.load_automation_settings(strict=True)
        state = storage.load_proxy_check_state()
        if settings.get("auto_proxy_check") is not True:
            if state.get("status") != "disabled":
                storage.save_proxy_check_state({**state, "status": "disabled"})
            return {"status": "disabled"}
        if clock() < next_check_at(settings, state):
            return {"status": "waiting"}
        state = {"status": "running", "started_at": clock(),
                 "last_result": state.get("last_result"), "finished_at": state.get("finished_at")}
        storage.save_proxy_check_state(state)
        result = checker(storage, int(settings.get("proxy_check_sample_size", 50)),
                         prune_on_full_failure=False, control_tester=probe_direct_connection, strict=True)
        counts = {name: result.get(name) for name in (
            "sampled", "connected", "failed", "deleted", "full_failure_protected", "control_connected", "tested_at")}
        state.update(status="protected" if result.get("full_failure_protected") else "completed",
                     finished_at=clock(), last_result=counts)
        storage.save_proxy_check_state(state)
        return state
    except Exception as exc:
        state.update(status="error", finished_at=clock(), error_type=type(exc).__name__)
        try:
            storage.save_proxy_check_state(state)
        except Exception:
            pass
        return state


def main():
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    while not stopping.is_set():
        result = run_tick(store)
        if result["status"] not in {"disabled", "waiting"}:
            print("Proxy maintenance " + json.dumps(result), flush=True)
        stopping.wait(SCAN_SECONDS)


if __name__ == "__main__":
    main()

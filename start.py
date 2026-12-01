import os
import signal
import subprocess
import sys
import time
import hashlib
from pathlib import Path

_dependency_lock = Path(__file__).resolve().with_name("deploy_dependencies.json")
if _dependency_lock.is_file():
    _vendor = _dependency_lock.parent / ("runtime_" + hashlib.sha256(_dependency_lock.read_bytes()).hexdigest()[:16])
    if not _vendor.is_dir():
        raise RuntimeError("Release dependencies have not been installed")
    sys.path.insert(0, str(_vendor))
    os.environ["PYTHONPATH"] = str(_vendor) + os.pathsep + os.environ.get("PYTHONPATH", "")

from proxy_pool import restore_runtime_proxy_file
from supabase_store import store


processes = {}
stopping = False


def commands():
    port = os.getenv("PORT", "10000")
    return {
        "panel": [
            sys.executable,
            "-m",
            "gunicorn",
            "--bind",
            f"0.0.0.0:{port}",
            "--workers",
            "1",
            "--threads",
            "4",
            "--timeout",
            "75",
            "--access-logfile",
            "-",
            "--access-logformat",
            '%({x-forwarded-for}i)s %({x-request-id}i)s %(m)s %(U)s %(s)s %(L)s',
            "panel:app",
        ],
        "bot": [sys.executable, "bot.py"],
        "api-maintenance": [sys.executable, "api_maintenance.py"],
        "proxy-maintenance": [sys.executable, "proxy_maintenance.py"],
    }


def start(name, command):
    print(f"Starting {name}...", flush=True)
    processes[name] = subprocess.Popen(command)


def stop_all(*_):
    global stopping
    stopping = True
    for process in processes.values():
        if process.poll() is None:
            process.terminate()
    deadline = time.time() + 10
    for process in processes.values():
        timeout = max(0, deadline - time.time())
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()


def main():
    signal.signal(signal.SIGINT, stop_all)
    signal.signal(signal.SIGTERM, stop_all)
    try:
        summary = restore_runtime_proxy_file(store)
        print(f'Loaded {summary["active"]} active proxies from persistent storage', flush=True)
    except Exception as exc:
        print(f"Proxy pool restore failed: {type(exc).__name__}", flush=True)
    configured = commands()
    for name, command in configured.items():
        start(name, command)

    while not stopping:
        for name, process in list(processes.items()):
            exit_code = process.poll()
            if exit_code is not None and not stopping:
                print(f"{name} exited with {exit_code}; restarting in 5 seconds", flush=True)
                time.sleep(5)
                start(name, configured[name])
        time.sleep(1)


if __name__ == "__main__":
    main()

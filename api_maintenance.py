"""Supervised API token renewal, independent of Telegram polling availability."""
import json
import signal
import threading

from supabase_store import store
from feature_controls import FeatureDisabled, require_features


def main():
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    while not stopping.is_set():
        try:
            require_features(store, "convert_api")
            result = store.rotate_due_account_tokens()
            print("API rotation scan " + json.dumps(result), flush=True)
        except FeatureDisabled:
            print("API rotation paused by feature settings", flush=True)
        except Exception as exc:
            print("API rotation scan failed: " + type(exc).__name__, flush=True)
        stopping.wait(60)


if __name__ == "__main__":
    main()

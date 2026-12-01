import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "vendor"))
sys.path.insert(1, str(ROOT))
os.chdir(ROOT)

from gunicorn.app.wsgiapp import run

sys.argv = [
    "gunicorn", "--bind", "0.0.0.0:" + os.environ.get("PORT", "10000"),
    "--workers", "1", "--threads", "4", "--timeout", "45",
    "--access-logfile", "-", "--access-logformat", "%(m)s %(U)s %(s)s %(L)s",
    "app:create_app()",
]
run()

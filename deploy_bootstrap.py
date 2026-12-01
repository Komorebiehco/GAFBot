"""Install verified release dependencies without package scripts or cleanup."""

import hashlib
import io
import json
import stat
import tarfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent


def write_member(root, name, content):
    parts = PurePosixPath(name).parts
    if not parts or name.startswith("/") or ".." in parts or "\\" in name:
        raise ValueError("invalid_dependency_path")
    if len(parts) > 2 and parts[0].endswith(".data") and parts[1] in {"purelib", "platlib"}:
        parts = parts[2:]
    target = root.joinpath(*parts)
    target.resolve().relative_to(root.resolve())
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if target.read_bytes() != content:
            raise ValueError("dependency_collision")
    else:
        target.write_bytes(content)


def main():
    lock_bytes = (ROOT / "deploy_dependencies.json").read_bytes()
    vendor = ROOT / ("runtime_" + hashlib.sha256(lock_bytes).hexdigest()[:16])
    vendor.mkdir(exist_ok=True)
    for package in json.loads(lock_bytes):
        if not package["url"].startswith("https://files.pythonhosted.org/"):
            raise ValueError("unexpected_dependency_host")
        with urllib.request.urlopen(package["url"], timeout=90) as response:
            data = response.read(package["size"] + 1)
        if len(data) != package["size"] or hashlib.sha256(data).hexdigest() != package["sha256"]:
            raise ValueError("dependency_integrity_failure")
        if package["kind"] == "wheel":
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if sum(member.file_size for member in archive.infolist()) > 600 * 1024 * 1024:
                    raise ValueError("dependency_archive_limit")
                for member in archive.infolist():
                    if stat.S_ISLNK(member.external_attr >> 16):
                        raise ValueError("dependency_symlink")
                    if not member.is_dir():
                        write_member(vendor, member.filename, archive.read(member))
        elif package["name"] == "pyaes":
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
                for member in archive.getmembers():
                    parts = PurePosixPath(member.name).parts
                    if member.isfile() and len(parts) > 2 and parts[1] == "pyaes":
                        write_member(vendor, str(PurePosixPath(*parts[1:])), archive.extractfile(member).read())
        else:
            raise ValueError("unsupported_dependency")
        print("Dependency verified: " + package["name"] + "==" + package["version"], flush=True)
    import sys
    sys.path.insert(0, str(vendor))
    import flask, telegram, telethon, requests, cryptography, gunicorn, python_socks
    from opentele.td import TDesktop
    print("Application dependencies verified", flush=True)


if __name__ == "__main__":
    main()

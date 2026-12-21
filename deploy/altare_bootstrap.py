from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import zipfile

ROOT = "/home/container"
PROJECT = os.path.join(ROOT, "project")
ARCHIVE = os.path.join(ROOT, "youtube-niche-hunter-web.zip")
TMP_DIR = os.path.join(ROOT, "tmp")
UNPACK_MARKER = os.path.join(PROJECT, ".unpacked")
DEPS_MARKER = os.path.join(PROJECT, ".deps_installed")
# Unpack sentinel: the Streamlit app.py was removed at the FastAPI cutover, so
# the marker moved to a file that always exists in a fresh extract.
SENTINEL = os.path.join(PROJECT, "web", "server.py")


def log(message: str) -> None:
    print(f"[bootstrap] {message}", flush=True)


def prepare_tmp() -> None:
    os.makedirs(TMP_DIR, exist_ok=True)
    os.environ["TMPDIR"] = TMP_DIR
    os.environ["TMP"] = TMP_DIR
    os.environ["TEMP"] = TMP_DIR
    os.environ["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"


def extract_archive() -> None:
    if not os.path.isfile(ARCHIVE):
        raise FileNotFoundError(ARCHIVE)
    os.makedirs(PROJECT, exist_ok=True)
    base = os.path.realpath(PROJECT)
    with zipfile.ZipFile(ARCHIVE) as bundle:
        for info in bundle.infolist():
            name = info.filename.replace("\\", "/")
            if name.endswith("/"):
                continue
            parts = [part for part in name.split("/") if part not in ("", ".")]
            if not parts or any(part == ".." for part in parts):
                continue
            target = os.path.realpath(os.path.join(base, *parts))
            if not (target == base or target.startswith(base + os.sep)):
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with bundle.open(info) as source, open(target, "wb") as destination:
                shutil.copyfileobj(source, destination)
    with open(UNPACK_MARKER, "w", encoding="utf-8") as handle:
        handle.write("ok\n")


def ensure_project() -> None:
    archive_mtime = os.path.getmtime(ARCHIVE) if os.path.isfile(ARCHIVE) else 0.0
    marker_mtime = os.path.getmtime(UNPACK_MARKER) if os.path.isfile(UNPACK_MARKER) else 0.0
    if not os.path.isfile(SENTINEL) or archive_mtime > marker_mtime:
        log("Extracting project archive")
        extract_archive()


def _requirements_hash(path: str) -> str:
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def ensure_dependencies() -> None:
    requirements = os.path.join(PROJECT, "requirements.txt")
    if not os.path.isfile(requirements):
        log("No requirements.txt found in project")
        return
    current_hash = _requirements_hash(requirements)
    if os.path.isfile(DEPS_MARKER):
        try:
            with open(DEPS_MARKER, "r", encoding="utf-8") as handle:
                if handle.read().strip() == current_hash:
                    return
        except OSError:
            pass
    log("Installing Python dependencies")
    subprocess.run([sys.executable, "-m", "pip", "cache", "purge"], check=False)
    subprocess.check_call([
        sys.executable,
        "-m",
        "pip",
        "install",
        "--no-cache-dir",
        "--disable-pip-version-check",
        "-r",
        requirements,
    ])
    with open(DEPS_MARKER, "w", encoding="utf-8") as handle:
        handle.write(current_hash)
    log("Dependencies installed")


def main() -> None:
    prepare_tmp()
    os.makedirs(PROJECT, exist_ok=True)
    ensure_project()
    ensure_dependencies()
    port = os.environ.get("SERVER_PORT") or os.environ.get("PORT") or "8501"
    log(f"Starting uvicorn on 0.0.0.0:{port}")
    os.chdir(PROJECT)
    os.execv(sys.executable, [
        sys.executable,
        "-m",
        "uvicorn",
        "web.server:app",
        "--host",
        "0.0.0.0",
        "--port",
        port,
        "--proxy-headers",
        "--forwarded-allow-ips",
        "*",
    ])


main()

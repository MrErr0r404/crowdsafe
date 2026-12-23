"""One command to start CrowdSafe:  python run.py

First start: makes a virtual environment, installs packages and builds the frontend (needs internet once).
Later starts work offline.

    python run.py [--port 8000] [--no-browser]
    python run.py adduser <name> <viewer|operator|supervisor>
    python run.py test
"""
import hashlib
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
PY = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
FRONT = ROOT / "frontend"


# YOLOX-S from Megvii, Apache 2.0. The hash makes sure this exact file is used.
MODEL = ROOT / "models/yolox_s.onnx"
MODEL_URL = "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx"
MODEL_SHA256 = "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063"


def digest(*files):
    h = hashlib.sha256()
    for f in files:
        h.update(f.read_bytes())
    return h.hexdigest()


def once(stamp: Path, key: str, work):
    """Do the work again only when its inputs changed."""
    if not stamp.exists() or stamp.read_text() != key:
        work()
        stamp.write_text(key)


def model():
    """Fetch the person detector for video counting. Everything else works without it."""
    if MODEL.exists():
        return
    print("Downloading the person detector for video counting (36 MB)", flush=True)
    try:
        with urllib.request.urlopen(MODEL_URL, timeout=60) as r:
            data = r.read()
        if hashlib.sha256(data).hexdigest() != MODEL_SHA256:
            raise OSError("the downloaded file is not the expected one")
        MODEL.parent.mkdir(exist_ok=True)
        part = MODEL.with_suffix(".part")
        part.write_bytes(data)
        part.replace(MODEL)
    except OSError as e:
        print(f"Video counting is off until the next start: {e}", flush=True)


def setup():
    if sys.version_info < (3, 11):
        sys.exit("CrowdSafe needs Python 3.11 or newer.")
    if not PY.exists():
        print("Creating the Python environment", flush=True)
        subprocess.check_call([sys.executable, "-m", "venv", str(VENV)])
    req = ROOT / "backend/requirements-dev.txt"

    def pip():
        print("Installing Python packages", flush=True)
        subprocess.check_call([str(PY), "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r", str(req)])
    once(VENV / ".crowdsafe", digest(req, ROOT / "backend/requirements.txt"), pip)
    model()

    npm = shutil.which("npm")
    sources = sorted(p for p in [*(FRONT / "src").rglob("*"), FRONT / "index.html", FRONT / "package-lock.json"] if p.is_file())

    def build():
        if not npm:
            sys.exit("Node.js 20 or newer is needed to build the frontend. Install it from https://nodejs.org and run this again.")
        print("Building the frontend", flush=True)
        if not (FRONT / "node_modules").exists():
            subprocess.check_call([npm, "ci", "--no-audit", "--no-fund"], cwd=FRONT)
        subprocess.check_call([npm, "run", "build"], cwd=FRONT)
    if not (FRONT / "dist/index.html").exists():
        (FRONT / "dist/.crowdsafe").unlink(missing_ok=True)
    once(FRONT / "dist/.crowdsafe", digest(*sources), build)


def free_port(first):
    for port in range(first, first + 20):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)):
                return port
    sys.exit("No free port found. Choose one with --port.")


def open_when_ready(url):
    for _ in range(240):
        try:
            urllib.request.urlopen(url + "/api/v1/meta", timeout=1).read()
            webbrowser.open(url)
            return
        except OSError:
            time.sleep(0.5)


def main():
    args = sys.argv[1:]
    if args[:1] in (["-h"], ["--help"]):
        sys.exit(__doc__)
    setup()
    if args[:1] == ["adduser"]:
        sys.exit(subprocess.call([str(PY), "-m", "app.users", *args[1:]], cwd=ROOT / "backend"))
    if args[:1] == ["test"]:
        code = subprocess.call([str(PY), "-m", "pytest"], cwd=ROOT / "backend")
        sys.exit(code or subprocess.call([shutil.which("npm"), "test"], cwd=FRONT))
    port = args[args.index("--port") + 1] if "--port" in args else os.environ.get("PORT") or free_port(8000)
    url = f"http://127.0.0.1:{port}"
    print(f"CrowdSafe is starting at {url}. Press Ctrl+C to stop.", flush=True)
    if "--no-browser" not in args:
        threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
    # Loopback only. Put a reverse proxy with HTTPS in front of it to serve other machines.
    cmd = [str(PY), "-m", "uvicorn", "app.main:create_app", "--factory", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"]
    try:
        sys.exit(subprocess.call(cmd, cwd=ROOT / "backend"))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

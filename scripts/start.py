#!/usr/bin/env python3
"""A single local process serves the API, worker, and built React application."""

import argparse
import os
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description="Ctrl+Tea Lecture Studio")
parser.add_argument("--port", type=int, default=8765)
parser.add_argument(
    "--personal", action="store_true", help="Local single-user SQLite on loopback only"
)
parser.add_argument("--dev", action="store_true")
parser.add_argument("--open-browser", action="store_true")
args = parser.parse_args()
provider_env = {}
if args.personal:
    # Never import authentication, database, path or executable settings from .env.
    import re
    from dotenv import dotenv_values

    for name, value in dotenv_values(
        root / ".env", interpolate=False, encoding="utf-8-sig"
    ).items():
        if value and (
            name
            in {
                "GEMINI_API_KEY",
                "COHERE_API_KEY",
                "HF_TOKEN",
                "CTRLTEA_GEMINI_MODEL",
                "CTRLTEA_ASR_CHUNK_SECONDS",
                "CTRLTEA_ASR_MAX_BYTES",
            }
            or re.fullmatch(
                r"CTRLTEA_(AUTHOR|REVIEW|STYLE|REVISE|CLEAN|SUMMARY|ASR|PRINTED|HANDWRITTEN|SVG|GEMINI_AUDIO|GEMINI_OCR)_(ENABLED|MODEL|SPACE|API_NAME)",
                name,
            )
        ):
            provider_env[name] = value
    os.environ["CTRLTEA_AUTH_MODE"] = "local"
    os.environ["CTRLTEA_DB_BACKEND"] = "sqlite"
    os.environ.pop("CTRLTEA_PUBLIC_ORIGIN", None)
os.chdir(root)
sys.path.insert(0, str(root / "backend"))
from ctrltea.runtime import find_binary

for tool in ("pandoc", "tesseract", "libreoffice"):
    try:
        find_binary(tool)
    except ValueError as error:
        print(f"Optional feature unavailable: {error}", file=sys.stderr)
if not (root / "frontend/dist/index.html").exists():
    sys.exit("Build the frontend first: cd frontend && npm ci && npm run build")
os.environ["PYTHONPATH"] = (
    str(root / "backend") + os.pathsep + os.environ.get("PYTHONPATH", "")
)
command = [
    sys.executable,
    "-m",
    "uvicorn",
    "ctrltea.api:app",
    "--host",
    "127.0.0.1",
    "--port",
    str(args.port),
]
if args.dev:
    command.append("--reload")
browser_url = os.environ.get(
    "CTRLTEA_PUBLIC_ORIGIN", f"http://127.0.0.1:{args.port}"
).rstrip("/")


def open_when_ready():
    url = browser_url
    for _ in range(80):
        try:
            with urllib.request.urlopen(url + "/api/health", timeout=0.5) as response:
                if response.status == 200:
                    webbrowser.open(url)
                    return
        except OSError:
            pass
        time.sleep(0.25)


if args.open_browser:
    threading.Thread(target=open_when_ready, daemon=True).start()
print(f"Ctrl+Tea: {browser_url}", flush=True)
raise SystemExit(subprocess.call(command, env={**provider_env, **os.environ}))

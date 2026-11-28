"""Builds the ready-to-run download: the app plus its own Python, so nothing else needs installing.
Run by GitHub Actions (.github/workflows/bundle.yml). Usage: python tools/build_bundle.py <windows|mac> <out_dir>"""
import json
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY_WIN = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip"
GET_PIP = "https://bootstrap.pypa.io/get-pip.py"
SKIP = {"dist", ".git", ".github", ".venv", "tests", "tools", "__pycache__", ".previous", "python", ".pytest_cache"}
SKIP_FILES = {"install_windows.bat", "install_mac.command", "start_windows.bat", "start_mac.command", "make_shortcut_windows.bat"}


def fetch(url, dest):
    req = urllib.request.Request(url, headers={"User-Agent": "bundle-build"})
    with urllib.request.urlopen(req, timeout=300) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f)


def copy_app(dst):
    dst.mkdir(parents=True, exist_ok=True)
    for p in ROOT.iterdir():
        if p.name in SKIP or p.name in SKIP_FILES or p.name.startswith("requirements-extras"):
            continue
        if p.is_dir():
            shutil.copytree(p, dst / p.name, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy2(p, dst / p.name)


def run(*cmd):
    print("+", " ".join(map(str, cmd)), flush=True)
    subprocess.run([str(c) for c in cmd], check=True)


def windows(out):
    root = out / "Live Transcriber"
    py = root / "python"
    copy_app(root)
    fetch(PY_WIN, out / "py.zip")
    zipfile.ZipFile(out / "py.zip").extractall(py)
    pth = next(py.glob("python*._pth"))
    lines = pth.read_text().splitlines()
    lines = [("import site" if ln.strip().lstrip("#").strip() == "import site" else ln) for ln in lines]
    pth.write_text("\n".join(lines + [".."]) + "\n")  # '..' is the app folder
    fetch(GET_PIP, out / "get-pip.py")
    run(py / "python.exe", out / "get-pip.py", "--no-warn-script-location")
    run(py / "python.exe", "-m", "pip", "install", "--only-binary=:all:", "--no-warn-script-location", "-r", ROOT / "requirements.txt")
    (root / "Live Transcriber.bat").write_text('@echo off\r\ncd /d "%~dp0"\r\npython\\python.exe app.py\r\nif errorlevel 1 pause\r\n')
    (root / "READ ME FIRST.txt").write_text("Double-click 'Live Transcriber.bat'. Nothing else needs installing.\r\n"
                                           "Windows may warn that the file is unrecognised the first time: choose More info, then Run anyway.\r\n")
    return root, py / "python.exe"


def mac(out):
    root = out / "Live Transcriber"
    copy_app(root)
    hdr = {"User-Agent": "bundle-build"}
    if os.environ.get("GITHUB_TOKEN"):
        hdr["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]  # avoids the anonymous rate limit
    api = json.load(urllib.request.urlopen(urllib.request.Request(
        "https://api.github.com/repos/astral-sh/python-build-standalone/releases/latest", headers=hdr)))
    asset = next(a for a in api["assets"] if "cpython-3.12" in a["name"] and "aarch64-apple-darwin-install_only.tar.gz" in a["name"])
    fetch(asset["browser_download_url"], out / "py.tgz")
    with tarfile.open(out / "py.tgz") as t:
        t.extractall(root, filter="data")  # unpacks to root/python
    py = root / "python" / "bin" / "python3"
    run(py, "-m", "pip", "install", "--only-binary=:all:", "-r", ROOT / "requirements.txt")
    cmd = root / "Live Transcriber.command"
    cmd.write_text('#!/bin/bash\ncd "$(dirname "$0")" || exit 1\n./python/bin/python3 app.py || read -n 1 -s -r -p "Something went wrong. Press any key to close..."\n')
    cmd.chmod(0o755)
    (root / "READ ME FIRST.txt").write_text("Double-click 'Live Transcriber.command'. Nothing else needs installing.\n"
                                           "The first time, macOS may block it: right-click the file, choose Open, then Open again.\n"
                                           "This build is for Macs with Apple chips (M1 or newer).\n")
    return root, py


def smoke(py, root):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    code = ("import lt.web, lt.extras, lt.engine, faster_whisper, numpy; "
            "from lt import repair; print('imports ok; broken parts:', repair.broken())")
    run_env = subprocess.run([str(py), "-c", code], cwd=root, env=env, capture_output=True, text=True)
    print(run_env.stdout, run_env.stderr)
    if run_env.returncode or "broken parts: []" not in run_env.stdout:
        raise SystemExit("smoke test failed")
    run(py, "-m", "pip", "--version")
    run(py, "-m", "pip", "install", "--dry-run", "segno")  # proves add-ons can be downloaded later
    for p in list(root.rglob("__pycache__")):
        shutil.rmtree(p, ignore_errors=True)


def main():
    kind, out = sys.argv[1], Path(sys.argv[2]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    root, py = windows(out) if kind == "windows" else mac(out)
    smoke(py, root)
    name = f"LiveTranscriber-{(ROOT / 'VERSION').read_text().strip()}-{kind}"
    archive = shutil.make_archive(str(out / name), "zip", out, root.name)
    print("built", archive, round(Path(archive).stat().st_size / 2**20), "MB")


if __name__ == "__main__":
    main()

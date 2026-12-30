#!/usr/bin/env python3
"""From the Mac: check, install FINGERPRINT, or rollback an existing Bedroom TV."""
import argparse
import fcntl
import hashlib
import io
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time
import zipfile

# Only files owned by the release. Never walk the live directory or the repo.
FILES = (
    "server.py", "ai.py", "journal.py", "screen.py", "score.py",
    "www/by-dcldev-white.png", "www/by-dcldev.png", "www/guest.html", "www/icon.png",
    "www/remote.html", "www/tv.html",
    "youtube/background.js", "youtube/codec.js", "youtube/manifest.json", "youtube/tv.js",
    "youtube/watch.css", "youtube/watch.js",
)


def read_files(app, scorer=None):
    files = {}
    for name in FILES:
        path = scorer if name == "score.py" and scorer else app / name
        if app.is_symlink() or path.parent.is_symlink() or path.is_symlink() or not path.is_file():
            raise SystemExit(f"Missing or linked file: {name}. Check the installation first.")
        files[name] = path.read_bytes()
    return files


def archive(files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as bundle:
        for name in FILES:
            # A fixed timestamp keeps the fingerprint stable between calls.
            bundle.writestr(zipfile.ZipInfo(name), files[name])
    return data.getvalue()


def unpack(data):
    with zipfile.ZipFile(io.BytesIO(data)) as bundle:
        files = {name: bundle.read(name) for name in FILES}
    for name, content in files.items():
        if name.endswith(".py"):
            compile(content, name, "exec")
    return files


def install(app, files):
    # Finish staging before replacing any files. Each rename is atomic.
    with tempfile.TemporaryDirectory(dir=app) as tmp:
        for name, content in files.items():
            path = Path(tmp) / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(content)
            path.chmod(0o755 if name == "server.py" else 0o644)
        for name in files:
            (Path(tmp) / name).replace(app / name)
    # setup-tv.sh installs from this copy, so an old one would undo the update.
    copy = app.parent / "bedroomtv-code"
    if copy.is_dir():
        for name, content in files.items():
            path = copy / ("tests" if name == "score.py" else "app") / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
    subprocess.run(["systemctl", "--user", "restart", "bedroomtv"], check=True)
    # A simple systemd service can report success before Python finishes importing.
    time.sleep(1)
    subprocess.run(["systemctl", "--user", "is-active", "--quiet", "bedroomtv"], check=True)


def on_pi(home, action, expected, data):
    app = home / "bedroomtv"
    backup = home / "bedroomtv-previous.zip"
    current = read_files(app)
    if action == "rollback":
        if backup.is_symlink() or not backup.is_file():
            raise SystemExit("No regular rollback archive found.")
        install(app, unpack(backup.read_bytes()))
        print("Restored the previous release and restarted bedroomtv.")
        return

    new = unpack(data)
    old = archive(current)
    fingerprint = hashlib.sha256(old).hexdigest()[:16]
    changed = [name for name in FILES if current[name] != new[name]]
    if not changed:
        print("Already up to date.")
        return
    print("Different on the Pi:", ", ".join(changed))
    if action == "check":
        print("Check for Pi-only edits before installing. Installed fingerprint:", fingerprint)
        return
    if expected != fingerprint:
        raise SystemExit("Installed code changed. Run check again.")
    if backup.is_symlink():
        raise SystemExit("Refusing to replace a linked archive.")
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        path = Path(tmp) / backup.name
        path.write_bytes(old)
        path.chmod(0o600)
        path.replace(backup)
    try:
        install(app, new)
    except (OSError, subprocess.CalledProcessError):
        print("Update failed. Restoring the previous release.", file=sys.stderr)
        install(app, current)
        raise
    print("Installed and restarted bedroomtv.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "install", "rollback"))
    parser.add_argument("fingerprint", nargs="?")
    args = parser.parse_args()
    if (args.action == "install") != bool(args.fingerprint):
        parser.error("Only install takes a fingerprint. Get it with check.")
    if sys.argv[0] == "-c":  # The same script runs on the Pi over SSH.
        lock = os.open(Path.home() / "bedroomtv", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            on_pi(Path.home(), args.action, args.fingerprint, sys.stdin.buffer.read())
        finally:
            os.close(lock)
        return
    script = Path(__file__).resolve()
    repo = script.parent.parent
    data = b""
    if args.action != "rollback":
        data = archive(read_files(repo / "app", repo / "tests" / "score.py"))
    command = shlex.join(["python3", "-c", script.read_text(), *sys.argv[1:]])
    result = subprocess.run(["ssh", "-o", "BatchMode=yes", "bedroomtv", command], input=data)
    sys.exit(result.returncode)


if __name__ == "__main__":
    main()

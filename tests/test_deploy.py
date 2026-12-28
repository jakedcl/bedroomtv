"""Exercise both ends of deployment with a temporary home and fake systemctl."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "setup"))
import deploy


class Deploy(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.app = self.home / "bedroomtv"
        self.backup = self.home / "bedroomtv-previous.zip"
        self.calls = self.home / "calls"
        for name in deploy.FILES:
            path = self.app / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# previous release\n")
        self.private = ["keys.json", "settings.json", "chat.json", "journal/usage.json",
                        "scores/history.jsonl", "profile/file", "www/extra.html", "score_extra.py"]
        for name in self.private:
            path = self.app / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("untouched")
        self.script("ssh", 'for arg in "$@"; do command=$arg; done\nexec /bin/sh -c "$command"')
        self.script("systemctl", 'echo "$@" >> "$HOME/calls"\n'
                    'if [ "$2" = "$(/bin/cat "$HOME/fail" 2>/dev/null)" ]; then /usr/bin/grep -q "previous release" "$HOME/bedroomtv/server.py"; fi')
        (self.home / "python3").symlink_to(sys.executable)

    def script(self, name, body):
        path = self.home / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    def command(self, *args, ok=True):
        result = subprocess.run([sys.executable, str(REPO / "setup/deploy.py"), *args],
                                env={**os.environ, "PATH": str(self.home),
                                     "HOME": str(self.home)}, capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        return result.stdout

    def test_install_and_rollback(self):
        previous = deploy.read_files(self.app)
        copy = self.home / "bedroomtv-code"  # what setup-tv.sh installs from
        copy.mkdir()
        fingerprint = self.command("check").split()[-1]
        self.assertFalse(self.calls.exists() or self.backup.exists())
        self.command("install", fingerprint)
        self.assertEqual(deploy.read_files(self.app),
                         deploy.read_files(REPO / "app", REPO / "tests/score.py"))
        self.assertEqual(deploy.read_files(copy / "app", copy / "tests/score.py"), deploy.read_files(self.app))
        with zipfile.ZipFile(self.backup) as backup:
            self.assertEqual(set(backup.namelist()), set(deploy.FILES))
            self.assertEqual({name: backup.read(name) for name in backup.namelist()}, previous)
        self.command("install", fingerprint)  # identical release preserves rollback
        self.command("rollback")
        self.assertEqual(deploy.read_files(self.app), previous)
        self.assertEqual(deploy.read_files(copy / "app", copy / "tests/score.py"), previous)
        self.assertEqual(self.calls.read_text().splitlines(), ["--user restart bedroomtv", "--user is-active --quiet bedroomtv"] * 2)
        for name in self.private:
            self.assertEqual((self.app / name).read_text(), "untouched")

    def test_pi_only_edits_block_install(self):
        fingerprint = self.command("check").split()[-1]
        (self.app / "ai.py").write_text("# changed on Pi")
        self.command("install", fingerprint, ok=False)
        self.assertEqual((self.app / "ai.py").read_text(), "# changed on Pi")
        self.assertFalse(self.calls.exists() or self.backup.exists())

    def test_restart_failure_restores_previous_files(self):
        previous = deploy.read_files(self.app)
        for failure in ("restart", "is-active"):
            with self.subTest(failure=failure):
                (self.home / "fail").write_text(failure)
                self.calls.write_text("")
                self.command("install", self.command("check").split()[-1], ok=False)
                self.assertEqual(deploy.read_files(self.app), previous)
                calls = self.calls.read_text().splitlines()
                self.assertEqual(calls.count("--user restart bedroomtv"), 2)
                self.assertEqual(calls[-1], "--user is-active --quiet bedroomtv")

    def test_missing_backup_and_linked_files_fail_closed(self):
        self.command("rollback", ok=False)
        path = self.app / "www"
        path.rename(self.app / "other")
        path.symlink_to(self.app / "other")
        self.command("check", ok=False)
        self.assertFalse(self.calls.exists() or self.backup.exists())

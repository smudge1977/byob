import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path


BACKUP = Path(__file__).with_name("byob-backup")

DOCKER = """#!/usr/bin/python3
import os, pathlib, sys
args = sys.argv[1:]
state = pathlib.Path(os.environ["FAKE_STATE"])
if args[0] == "inspect":
    if "range .Mounts" in args[2]:
        print("/var/www/flarum")
    else:
        print((state / "forum").read_text())
elif args[0] == "ps":
    if (state / "forum").read_text() == "true":
        print("flarum-flarum-1")
elif args[0] == "volume":
    print("local" if ".Driver" in args[3] else os.environ["FAKE_VOLUME"])
elif args[0] == "stop":
    (state / "forum").write_text("false")
    if os.environ.get("FAKE_STOP_FAIL"):
        sys.exit(1)
elif args[0] == "start":
    (state / "forum").write_text("true")
else:
    sys.exit(2)
"""

SYSTEMCTL = """#!/usr/bin/python3
import os, pathlib, sys
args = sys.argv[1:]
state = pathlib.Path(os.environ["FAKE_STATE"])
if args[0] == "show":
    print(os.environ.get("FAKE_BOT_RESULT", "success") if "Result" in args[2]
          else (state / "bot").read_text())
elif args[0] == "stop":
    (state / "bot").write_text(os.environ.get("FAKE_BOT_STOP_STATE", "inactive"))
    if os.environ.get("FAKE_BOT_STOP_FAIL"):
        sys.exit(1)
elif args[0] == "start":
    (state / "bot").write_text("active")
else:
    sys.exit(2)
"""


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.state = root / "state"
        self.state.mkdir()
        (self.state / "bot").write_text("active")
        (self.state / "forum").write_text("true")
        volume = root / "volume"
        volume.mkdir()
        (volume / "data").write_text("forum data")
        self.archives = root / "backups"
        self.archives.mkdir()
        for date in ("20200101", "20200102"):
            (self.archives / f"flarum-{date}T000000Z.tar.gz").write_text("old")
        binaries = root / "bin"
        binaries.mkdir()
        for name, content in (("docker", DOCKER), ("systemctl", SYSTEMCTL)):
            path = binaries / name
            path.write_text(content)
            path.chmod(0o755)
        script = BACKUP.read_text().replace("/var/backups/byob", str(self.archives))
        script = script.replace("/run/byob", str(root / "run"))
        script = script.replace(" -o root -g root", "")
        self.script = root / "backup"
        self.script.write_text(script)
        self.env = os.environ | {
            "PATH": f"{binaries}:/usr/bin:/bin",
            "FAKE_STATE": str(self.state),
            "FAKE_VOLUME": str(volume),
        }

    def run_backup(self, **environment):
        return subprocess.run(
            ["bash", str(self.script)],
            env=self.env | environment,
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )

    def test_backup_restores_services_and_keeps_two_archives(self):
        result = self.run_backup()
        self.assertEqual(result.returncode, 0, result.stderr)
        archives = sorted(self.archives.glob("*.tar.gz"))
        self.assertEqual(len(archives), 2)
        self.assertTrue(archives[0].name.startswith("flarum-20200102"))
        with tarfile.open(archives[1]) as archive:
            self.assertEqual(archive.extractfile("./data").read(), b"forum data")
        self.assertEqual((self.state / "forum").read_text(), "true")
        self.assertEqual((self.state / "bot").read_text(), "active")

    def test_failure_retains_archives_and_restarts_stopped_services(self):
        result = self.run_backup(FAKE_STOP_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(list(self.archives.glob("*.tar.gz"))), 2)
        self.assertEqual((self.state / "forum").read_text(), "true")
        self.assertEqual((self.state / "bot").read_text(), "active")

    def test_failed_bot_drain_does_not_restart_or_stop_forum(self):
        result = self.run_backup(FAKE_BOT_RESULT="timeout")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.state / "forum").read_text(), "true")
        self.assertEqual((self.state / "bot").read_text(), "inactive")
        self.assertEqual(len(list(self.archives.glob("*.tar.gz"))), 2)

    def test_bot_turn_failure_backups_and_restarts_bot(self):
        result = self.run_backup(FAKE_BOT_RESULT="exit-code")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("turn failed while draining", result.stderr)
        self.assertEqual((self.state / "forum").read_text(), "true")
        self.assertEqual((self.state / "bot").read_text(), "active")
        archives = sorted(self.archives.glob("*.tar.gz"))
        self.assertEqual(len(archives), 2)
        with tarfile.open(archives[-1]) as archive:
            self.assertEqual(archive.extractfile("./data").read(), b"forum data")

    def test_failed_stop_with_exited_turn_restarts_bot(self):
        result = self.run_backup(
            FAKE_BOT_RESULT="exit-code", FAKE_BOT_STOP_STATE="failed", FAKE_BOT_STOP_FAIL="1"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.state / "bot").read_text(), "active")

    def test_failed_turn_does_not_backup_if_bot_is_still_active(self):
        result = self.run_backup(FAKE_BOT_RESULT="exit-code", FAKE_BOT_STOP_STATE="active")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.state / "forum").read_text(), "true")
        self.assertEqual(len(list(self.archives.glob("*.tar.gz"))), 2)


if __name__ == "__main__":
    unittest.main()

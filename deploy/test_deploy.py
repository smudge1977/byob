import os
import subprocess
import tempfile
import unittest
from pathlib import Path


DEPLOY = Path(__file__).with_name("byob-deploy")

COMMAND = """#!/usr/bin/python3
import os, pathlib, sys
name = pathlib.Path(sys.argv[0]).name
args = sys.argv[1:]
with open(os.environ["EVENTS"], "a") as log:
    log.write(name + " " + " ".join(args) + "\\n")
if name == "git":
    if "rev-parse" in args:
        print("old" if "HEAD" in args else "new")
elif name == "systemctl":
    if args[0] == "show":
        if "ActiveState" in args:
            print(os.environ.get("BOT_STATE", "active"))
        else:
            print("timeout" if os.environ.get("FAIL_DRAIN") else "success")
    elif args[0] == "is-active":
        print("active")
elif name == "docker" and "exec" in args and os.environ.get("FAIL_EXTENSION"):
    sys.exit(1)
elif name == "runuser" and os.environ.get("FAIL_SYNC"):
    sys.exit(1)
elif name == "runuser" and os.environ.get("FAIL_MISSIONS") and "-c" in args:
    sys.exit(1)
"""


class DeployTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        repo = root / "repo"
        (repo / "deploy").mkdir(parents=True)
        (repo / "deploy" / "byob-backup").write_text(
            'echo backup >> "$EVENTS"\n'
        )
        (root / "run").mkdir()
        binaries = root / "bin"
        binaries.mkdir()
        for name in ("git", "systemctl", "docker", "runuser", "curl", "flock", "install"):
            path = binaries / name
            path.write_text(COMMAND)
            path.chmod(0o755)
        script = DEPLOY.read_text().replace("/opt/byob/current", str(repo))
        script = script.replace("/run/byob", str(root / "run"))
        script = script.replace("if [[ $EUID -ne 0 ]]; then", "if false; then")
        self.script = root / "deploy"
        self.script.write_text(script)
        self.events = root / "events"
        self.env = os.environ | {"PATH": f"{binaries}:/usr/bin:/bin", "EVENTS": str(self.events)}

    def deploy(self, **environment):
        result = subprocess.run(
            ["bash", str(self.script), "new"],
            env=self.env | environment,
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
        return result, self.events.read_text().splitlines()

    def test_installs_extension_after_backup_before_start(self):
        result, events = self.deploy()
        self.assertEqual(result.returncode, 0, result.stderr)
        backup = events.index("backup")
        extension = next(i for i, event in enumerate(events) if " exec " in event)
        start = events.index("systemctl start byob.service")
        self.assertLess(backup, extension)
        self.assertLess(extension, start)

    def test_extension_failure_does_not_restart_bot_or_roll_back_forum(self):
        result, events = self.deploy(FAIL_EXTENSION="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("leaving the bot stopped", result.stderr)
        self.assertNotIn("systemctl start byob.service", events)
        self.assertFalse(any("checkout --detach old" in event for event in events))

    def test_failed_drain_does_not_start_bot(self):
        result, events = self.deploy(FAIL_DRAIN="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("did not drain cleanly", result.stderr)
        self.assertNotIn("systemctl start byob.service", events)
        self.assertNotIn("backup", events)

    def test_previously_failed_bot_can_be_deployed(self):
        result, events = self.deploy(BOT_STATE="failed", FAIL_DRAIN="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("systemctl stop byob.service", events)
        self.assertIn("systemctl start byob.service", events)

    def test_invalid_missions_leave_bot_stopped(self):
        result, events = self.deploy(FAIL_MISSIONS="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Mission plans are unavailable or invalid", result.stderr)
        self.assertNotIn("systemctl start byob.service", events)
        self.assertFalse(any("docker compose" in event for event in events))

    def test_installs_service_before_start(self):
        result, events = self.deploy()
        self.assertEqual(result.returncode, 0, result.stderr)
        install = next(i for i, event in enumerate(events) if "deploy/byob.service" in event)
        reload = events.index("systemctl daemon-reload")
        start = events.index("systemctl start byob.service")
        self.assertLess(install, reload)
        self.assertLess(reload, start)


if __name__ == "__main__":
    unittest.main()

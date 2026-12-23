import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


WRAPPER = Path(__file__).with_name("drain_turn.py")


class DrainTurnTests(unittest.TestCase):
    def test_stop_waits_for_current_turn(self):
        with tempfile.TemporaryDirectory() as directory:
            ready = Path(directory) / "ready"
            release = Path(directory) / "release"
            child = (
                "import pathlib, sys, time\n"
                "pathlib.Path(sys.argv[1]).touch()\n"
                "while not pathlib.Path(sys.argv[2]).exists(): time.sleep(0.01)\n"
            )
            process = subprocess.Popen(
                [sys.executable, str(WRAPPER), "-c", child, str(ready), str(release)]
            )
            try:
                deadline = time.monotonic() + 10
                while not ready.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(ready.exists(), "child did not start")
                os.kill(process.pid, signal.SIGTERM)
                time.sleep(0.1)
                self.assertIsNone(process.poll())
                release.touch()
                self.assertEqual(process.wait(timeout=10), 0)
            finally:
                release.touch()
                if process.poll() is None:
                    process.kill()
                    process.wait()

    def test_failure_is_not_reported_as_success(self):
        result = subprocess.run(
            [sys.executable, str(WRAPPER), "-c", "raise SystemExit(7)"],
            check=False,
        )
        self.assertEqual(result.returncode, 7)


if __name__ == "__main__":
    unittest.main()

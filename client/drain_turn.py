import signal
import subprocess
import sys


def main():
    stopping = False

    def request_stop(_signum, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, request_stop)
    if stopping:
        return 0
    result = subprocess.run([sys.executable, *sys.argv[1:]], check=False)
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())

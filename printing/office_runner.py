"""Independent hard-deadline supervisor; inherited file leases survive web death."""
import os
import signal
import subprocess
import sys


def main():
    timeout = float(sys.argv[1])
    process = subprocess.Popen(sys.argv[2:], close_fds=False)
    try:
        return process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        # The supervisor owns this process group, including Office descendants.
        os.killpg(os.getpgrp(), signal.SIGKILL)
        return 124


if __name__ == '__main__':
    sys.exit(main())

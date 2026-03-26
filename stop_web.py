#!/usr/bin/env python3
"""
Stop script for WeChat Article Generator Web UI.
Stops both the React frontend and FastAPI backend servers.
"""

import os
import signal
import subprocess
import sys
from pathlib import Path


def kill_process_on_port(port):
    """Kill any process listening on the given port."""
    try:
        result = subprocess.run(
            ["lsof", "-ti", f":{port}"],
            capture_output=True,
            text=True
        )
        if result.stdout.strip():
            pids = result.stdout.strip().split('\n')
            for pid in pids:
                try:
                    os.kill(int(pid), signal.SIGKILL)
                    print(f"  Killed process {pid} on port {port}")
                except ProcessLookupError:
                    pass
            return True
    except FileNotFoundError:
        print("  lsof not found, skipping port-based kill")
    return False


def main():
    print("Stopping WeChat Article Generator servers...")
    print()

    pid_file_backend = Path(__file__).parent / ".web_server_backend.pid"
    pid_file_frontend = Path(__file__).parent / ".web_server_frontend.pid"

    # Kill backend by PID file
    if pid_file_backend.exists():
        try:
            pid = int(pid_file_backend.read_text().strip())
            os.kill(pid, signal.SIGKILL)
            print(f"  Killed backend process {pid}")
        except ProcessLookupError:
            print(f"  Backend process not found (may have already stopped)")
        except ValueError:
            pass
        pid_file_backend.unlink(missing_ok=True)

    # Kill frontend by PID file
    if pid_file_frontend.exists():
        try:
            pid = int(pid_file_frontend.read_text().strip())
            os.kill(pid, signal.SIGKILL)
            print(f"  Killed frontend process {pid}")
        except ProcessLookupError:
            print(f"  Frontend process not found (may have already stopped)")
        except ValueError:
            pass
        pid_file_frontend.unlink(missing_ok=True)

    # Also kill by port as backup
    print()
    print("Checking ports...")
    killed_backend = kill_process_on_port(8000)
    killed_frontend = kill_process_on_port(3000)

    if killed_backend or killed_frontend:
        print()
        print("  Ports 8000 and 3000 are now free")
    else:
        print("  No processes found on ports 8000 or 3000")

    print()
    print("All servers stopped.")


if __name__ == "__main__":
    main()

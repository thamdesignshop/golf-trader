#!/usr/bin/env python3
"""Desktop launcher for Golf Trader Dashboard.

- Checks if dashboard_server.py is already listening on http://127.0.0.1:8000/api/health
- If not, starts dashboard_server.py silently in the background (no console window)
- Waits until the server is ready, then opens http://localhost:8000/dashboard/
- Read-only market analytics dashboard — never connects to any broker or sends orders.
"""
import ctypes
import os
import subprocess
import sys
import time
import urllib.request
import webbrowser

PORT = 8000
HEALTH_URL = f"http://127.0.0.1:{PORT}/api/health"
DASHBOARD_URL = f"http://localhost:{PORT}/dashboard/"
HERE = os.path.dirname(os.path.abspath(__file__))


def server_ready(timeout: float = 0.8) -> bool:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def start_server():
    py_exe = os.path.join(HERE, ".venv", "Scripts", "python.exe")
    if not os.path.exists(py_exe):
        py_exe = sys.executable
    srv_script = os.path.join(HERE, "dashboard_server.py")
    log_path = os.path.join(HERE, "dashboard_server.log")

    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS

    with open(log_path, "a", encoding="utf-8") as logf:
        logf.write(f"\n=== Golf Trader Server Start: {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
        logf.flush()
        subprocess.Popen(
            [py_exe, srv_script, "--port", str(PORT)],
            cwd=HERE,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=logf,
            stderr=logf,
            creationflags=flags,
            close_fds=True,
        )


def alert_error(msg: str):
    if os.name == "nt":
        ctypes.windll.user32.MessageBoxW(0, msg, "Golf Trader", 0x10)
    else:
        print(msg, file=sys.stderr)


def main():
    no_browser = "--no-browser" in sys.argv
    if not server_ready():
        start_server()
        deadline = time.time() + 12.0
        while time.time() < deadline:
            if server_ready(timeout=0.5):
                break
            time.sleep(0.25)
        else:
            alert_error(
                "ไม่สามารถเริ่มเซิร์ฟเวอร์ Golf Trader บนพอร์ต 8000 ได้\n"
                f"กรุณาตรวจสอบไฟล์ log: {os.path.join(HERE, 'dashboard_server.log')}"
            )
            sys.exit(1)

    if not no_browser:
        webbrowser.open(DASHBOARD_URL)


if __name__ == "__main__":
    main()

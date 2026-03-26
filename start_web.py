#!/usr/bin/env python3
"""
Start script for WeChat Article Generator Web UI.
Starts both the React frontend (Vite dev server) and FastAPI backend.
"""

import os
import sys
import signal
import subprocess
import time
from pathlib import Path

PID_FILE_BACKEND = Path(__file__).parent / ".web_server_backend.pid"
PID_FILE_FRONTEND = Path(__file__).parent / ".web_server_frontend.pid"
FRONTEND_DIR = Path(__file__).parent / "frontend"


def check_dependencies():
    try:
        import fastapi
        import uvicorn
        import websockets
        print("✓ Backend dependencies are installed")
        return True
    except ImportError as e:
        print(f"✗ Missing dependency: {e}")
        print("\nPlease install dependencies:")
        print("  pip install -r requirements.txt")
        return False


def check_node():
    try:
        result = subprocess.run(
            ["node", "--version"],
            capture_output=True,
            text=True
        )
        if result.returncode == 0:
            print(f"✓ Node.js {result.stdout.strip()} installed")
            return True
    except FileNotFoundError:
        pass
    print("✗ Node.js not found")
    print("  Please install Node.js from https://nodejs.org/")
    return False


def check_npm_dependencies():
    node_modules = FRONTEND_DIR / "node_modules"
    if not node_modules.exists():
        print("Installing frontend dependencies...")
        result = subprocess.run(
            ["npm", "install"],
            cwd=FRONTEND_DIR,
            capture_output=True,
            text=True
        )
        if result.returncode != 0:
            print(f"✗ npm install failed: {result.stderr}")
            return False
        print("✓ Frontend dependencies installed")
    else:
        print("✓ Frontend dependencies already installed")
    return True


def check_env():
    env_file = Path(__file__).parent / ".env"
    if not env_file.exists():
        print("⚠ .env file not found")
        print("Please create .env file with required variables:")
        print("  DEEPSEEK_API_KEY=your_api_key")
        return False

    from dotenv import load_dotenv
    load_dotenv()

    if not os.getenv("DEEPSEEK_API_KEY"):
        print("✗ DEEPSEEK_API_KEY not set in .env")
        return False

    print("✓ Environment configured")
    return True


def cleanup():
    PID_FILE_BACKEND.unlink(missing_ok=True)
    PID_FILE_FRONTEND.unlink(missing_ok=True)


processes = []


def signal_handler(sig, frame):
    print("\n\nStopping servers...")
    for proc in processes:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except:
            try:
                proc.kill()
            except:
                pass
    cleanup()
    sys.exit(0)


def main():
    print("=" * 60)
    print("WeChat Article Generator - Web UI")
    print("=" * 60)
    print()

    if not check_dependencies():
        sys.exit(1)

    if not check_node():
        sys.exit(1)

    if not check_npm_dependencies():
        sys.exit(1)

    if not check_env():
        sys.exit(1)

    cleanup()

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    print()
    print("Starting servers...")
    print()

    # Start backend server
    print("  Starting backend API server on port 8000...")
    backend_proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "api_server:app",
            "--host",
            "0.0.0.0",
            "--port",
            "8000",
            "--ws-ping-interval",
            "30",
            "--ws-ping-timeout",
            "30",
        ],
    )
    processes.append(backend_proc)
    PID_FILE_BACKEND.write_text(str(backend_proc.pid))

    # Wait for backend to start
    time.sleep(2)

    # Start frontend dev server
    print("  Starting frontend dev server on port 3000...")
    frontend_proc = subprocess.Popen(
        ["npm", "run", "dev"],
        cwd=FRONTEND_DIR,
    )
    processes.append(frontend_proc)
    PID_FILE_FRONTEND.write_text(str(frontend_proc.pid))

    print()
    print("=" * 60)
    print("  Frontend UI: http://localhost:3000")
    print("  Backend API: http://localhost:8000")
    print("  API Docs:    http://localhost:8000/docs")
    print("=" * 60)
    print()
    print("To stop: python stop_web.py")
    print()

    # Wait for processes
    try:
        while True:
            time.sleep(1)
            # Check if processes are still running
            for proc in processes:
                if proc.poll() is not None:
                    print(f"\nProcess exited unexpectedly with code {proc.returncode}")
                    signal_handler(None, None)
    except KeyboardInterrupt:
        signal_handler(None, None)


if __name__ == "__main__":
    main()

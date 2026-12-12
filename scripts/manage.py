from __future__ import annotations

import argparse
from contextlib import ExitStack
from getpass import getpass
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"
OPENER = build_opener(ProxyHandler({}))


def port(value):
    number = int(value)
    if not 1024 <= number <= 65535:
        raise argparse.ArgumentTypeError("port must be between 1024 and 65535")
    return number


def command(module, *arguments):
    return [sys.executable, "-m", module, *arguments]


def check_ports(ports):
    if len(set(ports)) != len(ports):
        raise ValueError("Each service needs a different port")
    with ExitStack() as stack:
        for number in ports:
            listener = stack.enter_context(socket.socket())
            try:
                listener.bind((HOST, number))
            except OSError as exc:
                raise ValueError(f"Port {number} is not available") from exc


def stop(child):
    if child.poll() is not None:
        return
    try:
        child.terminate()
        child.wait(timeout=5)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=5)


def wait_until_ready(child, endpoint):
    deadline = monotonic() + 10
    while monotonic() < deadline:
        if child.poll() is not None:
            raise ValueError(f"Service exited during startup (code {child.returncode})")
        try:
            with OPENER.open(endpoint, timeout=0.4) as response:
                if response.status == 200 and child.poll() is None:
                    return
        except (URLError, OSError):
            sleep(0.15)
    raise ValueError(f"Service did not become ready: {endpoint}")


def run(options):
    mobile = [
        ("Mobile", options.mobile_port, "/health", command(
            "uvicorn", "apps.fastapi_scanner.mobile_demo:app", "--host", HOST,
            "--port", str(options.mobile_port), "--no-access-log", "--limit-concurrency", "16",
        )),
    ]
    desktop = [
        ("API", options.api_port, "/health", command(
            "uvicorn", "apps.fastapi_scanner.main:app", "--host", HOST,
            "--port", str(options.api_port), "--no-access-log", "--limit-concurrency", "16",
        )),
        ("Desktop", options.desktop_port, "/_stcore/health", command(
            "streamlit", "run", "apps/streamlit_scanner/app.py",
            "--server.address", HOST, "--server.port", str(options.desktop_port), "--server.headless", "true",
        )),
    ]
    services = mobile if options.profile == "preview" else [*desktop, *mobile]
    check_ports([number for _, number, _, _ in services])
    env = {**os.environ, "QUISHING_API_PORT": str(options.api_port)}
    with ExitStack() as stack:
        children = []
        for name, number, health, argv in services:
            child = subprocess.Popen(argv, cwd=ROOT, env=env)
            stack.callback(stop, child)
            children.append(child)
            wait_until_ready(child, f"http://{HOST}:{number}{health}")
            print(f"{name}: http://{HOST}:{number}", flush=True)
        print("Press Ctrl+C to stop the scanner.", flush=True)
        while all(child.poll() is None for child in children):
            sleep(0.25)
        raise ValueError("A scanner service exited; stopping the remaining services")


def main():
    parser = argparse.ArgumentParser(description="Run the local QR scanner")
    commands = parser.add_subparsers(dest="command", required=True)
    bootstrap = commands.add_parser("bootstrap")
    bootstrap.add_argument("username")
    start = commands.add_parser("run")
    start.add_argument("--profile", choices=["preview", "full"], default="full")
    start.add_argument("--api-port", type=port, default=8000)
    start.add_argument("--desktop-port", type=port, default=8501)
    start.add_argument("--mobile-port", type=port, default=8028)
    options = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    try:
        if options.command == "bootstrap":
            from apps.fastapi_scanner.database import bootstrap_admin

            password = getpass("Administrator password: ")
            if password != getpass("Repeat password: "):
                raise ValueError("Passwords differ")
            bootstrap_admin(options.username, password)
            print("Administrator created.")
        else:
            signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
            if hasattr(signal, "SIGBREAK"):
                signal.signal(signal.SIGBREAK, lambda *_: sys.exit(0))
            run(options)
    except KeyboardInterrupt:
        return
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()

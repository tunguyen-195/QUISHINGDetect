"""Run and verify one interactive Windows demo. External access is limited to the mobile gateway."""
import argparse
import ctypes
from ctypes import wintypes as wt
from contextlib import ExitStack, contextmanager
from getpass import getpass
import json
import msvcrt
import os
from pathlib import Path
import queue
import re
import signal
import socket
import subprocess
import sys
import threading
import time

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check import check, gateway_password, password_hash, port
from install import REPO, base, checked_code, need, verified_assets

sys.path.insert(0, str(REPO))
from apps.fastapi_scanner.database import bootstrap_admin

CONFIG = Path(__file__).with_name("Caddyfile")
HOST = "127.0.0.1"
TUNNEL_BANNER = re.compile(r"\|\s*(https://[a-z0-9]+(?:-[a-z0-9]+)*\.trycloudflare\.com)/?\s*\|\s*$")


def tunnel_url(line):
    match = TUNNEL_BANNER.search(line)
    return match.group(1) if match else None


def tunnel_event(line):
    # Report known provisioning failures without forwarding connector output.
    if "quick tunnel provisioning failed with status 429" in line.lower():
        return RuntimeError("Cloudflare rate-limited creation of the Quick Tunnel (HTTP 429). "
                            "No new phone URL was issued. Wait before starting another tunnel.")
    if "failed to parse quick tunnel id: invalid uuid length: 0" in line.lower():
        return RuntimeError("Cloudflare returned no usable Quick Tunnel ID. No new phone URL was issued. "
                            "Check the cloudflared version and retry later.")
    return tunnel_url(line)


def own_process_tree():
    """Windows closes this non-inheritable job handle on exit, even on terminal loss."""
    size = ctypes.c_size_t
    class Basic(ctypes.Structure):
        _fields_ = [("per_process", ctypes.c_int64), ("per_job", ctypes.c_int64),
                    ("flags", wt.DWORD), ("min_ws", size), ("max_ws", size),
                    ("active", wt.DWORD), ("affinity", size), ("priority", wt.DWORD),
                    ("scheduling", wt.DWORD)]
    class Extended(ctypes.Structure):
        _fields_ = [("basic", Basic), ("io_counters", ctypes.c_uint64 * 6),
                    ("memory_limits_and_peaks", size * 4)]
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.argtypes = (ctypes.c_void_p, wt.LPCWSTR)
    k.CreateJobObjectW.restype = wt.HANDLE
    k.SetInformationJobObject.argtypes = (wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD)
    k.AssignProcessToJobObject.argtypes = (wt.HANDLE, wt.HANDLE)
    k.GetCurrentProcess.restype = wt.HANDLE
    k.CloseHandle.argtypes = (wt.HANDLE,)
    job = k.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = Extended()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (k.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            and k.AssignProcessToJobObject(job, k.GetCurrentProcess())):
        error = ctypes.get_last_error()
        k.CloseHandle(job)
        raise OSError(f"Cannot isolate this demo's processes (Windows error {error}); use a normal terminal.")
    # The OS must keep this handle until our own process exits. Closing it here would stop us too.


@contextmanager
def child(name, argv, *, env=None, watch=None, graceful=False):
    events = queue.Queue()
    proc = subprocess.Popen(argv, cwd=REPO, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            encoding="utf-8", errors="replace",
                            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    def read():
        with proc.stdout:
            for line in proc.stdout:
                if watch:
                    event = watch(line)
                    if event:
                        events.put(event)
    try:
        threading.Thread(target=read, daemon=True).start()
        yield proc, events
    finally:
        if proc.poll() is None:
            if graceful:
                try:
                    proc.send_signal(signal.CTRL_BREAK_EVENT)
                    proc.wait(timeout=8)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
        print(f"Stopped {name}.")


def alive(*processes):
    for name, p in processes:
        if p.poll() is not None:
            raise RuntimeError(f"{name} exited (code {p.returncode}). Check the tool and port; see deploy/windows/README.md.")


def wait_event(events, live, timeout, message):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            event = events.get(timeout=0.2)
        except queue.Empty:
            alive(*live)
            continue
        if isinstance(event, RuntimeError):
            raise event
        alive(*live)
        return event
    raise RuntimeError(message)


def gate_listens(pid, ports):
    # Check all four listeners and the PID we launched before a tunnel may be created.
    numbers = ",".join(str(n) for n in ports)
    script = (
        "$ErrorActionPreference='Stop'; "
        f"$s=@(Get-NetTCPConnection -State Listen | Where-Object LocalPort -in {numbers}); "
        f"if ($s.Count -ne 4 -or @($s | Where-Object LocalAddress -ne '127.0.0.1').Count "
        f"-or -not ($s | Where-Object {{$_.LocalPort -eq {ports[-1]} -and $_.OwningProcess -eq {pid}}})) {{exit 1}}"
    )
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                   check=True, timeout=20, stdout=subprocess.DEVNULL)


def wait_edge(endpoint, live, timeout=60):
    """Poll anonymously for DNS/route propagation. Never send credentials on redirects."""
    end = time.monotonic() + timeout
    with httpx.Client(trust_env=False, follow_redirects=False, timeout=3) as client:
        while time.monotonic() < end:
            alive(*live)
            try:
                r = client.get(endpoint + "/health")
            except httpx.TransportError:
                time.sleep(1)
                continue
            if r.status_code == 401 and r.headers.get("www-authenticate","").lower().startswith("basic"):
                return
            if r.status_code not in (404, 429, 502, 503, 504, 530):
                raise RuntimeError(f"Expected an HTTP Basic challenge, got HTTP {r.status_code}; stopping the demo.")
            time.sleep(1)
    raise RuntimeError("Gateway unreachable or no authentication challenge before timeout.")


def session(local_only):
    need(sys.stdin.isatty(), "Use an interactive Windows terminal.")
    own_process_tree()
    root = base()
    state = root / "state"
    receipt = json.loads((state / "install.json").read_bytes())
    need(receipt.get("status") == "LOCAL_INSTALL_PASS" and Path(receipt["repo"]).resolve() == REPO
         and receipt["commit"] == checked_code(), "State belongs to another checkout/revision. Preserve it; choose a new QR_DEMO_BASE.")
    _, expected = verified_assets()
    for name, blob in expected.items():
        need((state / name).read_bytes() == blob, f"Installed asset differs from the verified ZIP: {name}")
    db = state / "scanner.sqlite3"
    os.environ.update(QUISHING_MODE="static_risk", QUISHING_DB_PATH=str(db),
                      QUISHING_MODEL_DIR=str(state / "private-model"), PYTHONNOUSERSITE="1")
    os.environ.pop("PYTHONPATH", None)
    api, desktop, mobile, gate = ports = [port("QR_"+key+"_PORT", n) for key,n in
                                          (("API",8000),("DESKTOP",8501),("MOBILE",8028),("GATE",8787))]
    need(len(set(ports)) == 4, "Choose four distinct ports using the QR_*_PORT settings.")
    with ExitStack() as sockets:
        for n in ports:
            probe = sockets.enter_context(socket.socket())
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                probe.bind((HOST,n))
            except OSError:
                raise RuntimeError(f"Port {n} is busy. Choose another demo port; leave the existing process running.") from None
    if not local_only:
        config = Path.home() / ".cloudflared"
        need(not any((config / n).exists() for n in ("config.yml","config.yaml"))
             and not any(k.upper().startswith("TUNNEL_") for k in os.environ),
             "Use a clean Windows account/terminal without existing tunnel configuration.")
    new = not db.exists()
    admin = getpass("Create qr-admin password (12+ characters): " if new else "Existing qr-admin password: ")
    need(12 <= len(admin) <= 200, "Administrator password must be 12 to 200 characters.")
    if new:
        need(admin == getpass("Repeat administrator password: "), "Administrator passwords differ.")
    viewer = gateway_password()
    need(viewer != admin, "Use a different password for the mobile demo.")
    hashed = password_hash(viewer)
    if new:
        bootstrap_admin("qr-admin", admin)

    mode = "local rehearsal only" if local_only else "HTTPS mobile demo"
    print(f"Starting {mode}. Checks and database: {state}")
    with ExitStack() as stack:
        start = lambda *args, **kw: stack.enter_context(child(*args, **kw))
        scan, ready = start("scanner", [sys.executable,"scripts/manage.py","run","--profile","full",
                            "--api-port",str(api),"--desktop-port",str(desktop),"--mobile-port",str(mobile)],
                            watch=lambda s: "ready" if "Press Ctrl+C to stop the scanner." in s else None, graceful=True)
        live = [("Scanner",scan)]
        wait_event(ready,live,50,"Scanner did not start; check local ports, model, DB and dependencies.")
        check("local",username="qr-admin",password=admin)
        del admin
        caddy, _ = start("gateway", ["caddy","run","--config",str(CONFIG),"--adapter","caddyfile"],
                         env={**os.environ,"QR_GATE_PORT":str(gate),"QR_MOBILE_PORT":str(mobile),"QR_DEMO_HASH":hashed})
        live.append(("Caddy",caddy))
        wait_edge(f"http://{HOST}:{gate}",live,12)
        gate_listens(caddy.pid,ports)
        check("gateway",password=viewer)
        print(f"Desktop: http://{HOST}:{desktop}  |  Mobile on this PC: http://{HOST}:{mobile}")
        if not local_only:
            tunnel, urls = start("tunnel", ["cloudflared","tunnel","--no-autoupdate","--url",f"http://{HOST}:{gate}"],
                                 watch=tunnel_event)
            live.append(("Cloudflare Tunnel",tunnel))
            url = wait_event(urls,live,75,"No Quick Tunnel URL. Check DNS/HTTPS and outbound Cloudflare port 7844.")
            wait_edge(url, live)
            check("public",public_url=url,password=viewer)
            print(f"Phone (HTTPS): {url}  |  Username: demo")
        del viewer
        print("Demo ready. Keep this terminal open; press Q or Ctrl+C to end this session.")
        while True:
            alive(*live)
            if msvcrt.kbhit() and msvcrt.getwch().lower() == "q":
                break
            time.sleep(0.2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-only", action="store_true")
    try:
        session(parser.parse_args().local_only)
    except KeyboardInterrupt:
        print("Demo interrupted.")
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError, httpx.HTTPError) as exc:
        sys.exit(f"Demo stopped: {exc}")

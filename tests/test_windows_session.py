"""Exercise session teardown and tunnel discovery on the supported Windows platform."""
import os
from pathlib import Path
import sys

import pytest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows demo launcher")


@pytest.fixture
def session(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "deploy/windows"))
    import session as controller
    return controller


def test_tunnel_banner(session):
    assert session.tunnel_url("2026-01-01 INF | https://demo-one.trycloudflare.com    |\n") == "https://demo-one.trycloudflare.com"
    for line in ("failed to reach https://api.trycloudflare.com", "| https://demo.trycloudflare.com.evil.test |",
                 "| http://demo.trycloudflare.com |", "| https://demo.trycloudflare.com/some-path |"):
        assert session.tunnel_url(line) is None


def test_service_is_reaped_on_failed_gate(session):
    argv = [sys.executable, "-u", "-c", "import time; print('listening'); time.sleep(60)"]
    with pytest.raises(RuntimeError, match="fixture gate"):
        with session.child("test service", argv, watch=lambda s: s.strip()) as (p, events):
            assert session.wait_event(events, [("test", p)], 10, "service not ready") == "listening"
            raise RuntimeError("fixture gate")
    assert p.poll() is not None


def test_early_exit_is_reported(session):
    with session.child("connector", [sys.executable, "-c", "raise SystemExit(7)"]) as (p, events):
        p.wait(timeout=10)
        with pytest.raises(RuntimeError, match="code 7"):
            session.wait_event(events, [("connector", p)], 1, "unexpected timeout")


@pytest.mark.parametrize(("line", "reason"), [
    ("quick tunnel provisioning failed with status 429: [10000] Tunnelstore request failed", "HTTP 429"),
    ("failed to parse quick Tunnel ID: invalid UUID length: 0", "no usable Quick Tunnel ID"),
])
def test_provisioning_failure_reaches_operator_after_connector_exit(session, line, reason):
    # A fast exit should preserve the reason without exposing the rest of stderr.
    code = "import sys; print(sys.argv[1], file=sys.stderr); sys.exit(1)"
    with session.child("connector", [sys.executable, "-c", code, line + " PRIVATE_MARKER"],
                       watch=session.tunnel_event) as (proc, events):
        proc.wait(timeout=10)
        with pytest.raises(RuntimeError, match=reason) as error:
            session.wait_event(events, [("connector", proc)], 2, "no URL")
        assert "PRIVATE_MARKER" not in str(error.value)

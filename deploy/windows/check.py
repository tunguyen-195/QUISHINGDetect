"""Functional checks. Read secrets from a terminal; never print response bodies or credentials."""
from getpass import getpass
import json
import math
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from install import FIXTURES, IDENTITY, base, checked_code, need

def port(name, default):
    n = int(os.environ.get(name) or default)
    need(1024 <= n <= 65535, "Invalid demo port")
    return n

def check(kind, public_url=None, password=None, username=None):
    import httpx
    state = base() / "state"
    need(checked_code() == json.loads((state / "install.json").read_bytes())["commit"], "Installed revision differs")
    spec = FIXTURES
    mobile = f"http://127.0.0.1:{port('QR_MOBILE_PORT', 8028)}"
    api = f"http://127.0.0.1:{port('QR_API_PORT', 8000)}"
    desktop = f"http://127.0.0.1:{port('QR_DESKTOP_PORT', 8501)}"
    gate = f"http://127.0.0.1:{port('QR_GATE_PORT', 8787)}"
    if kind == "public":
        need(isinstance(public_url, str) and re.fullmatch(r"https://[a-z0-9-]+\.trycloudflare\.com/?", public_url),
             "Use the exact HTTPS URL printed by your own running connector")
        gate = public_url.rstrip("/")
    def health(c, url, **kw):
        r = c.get(url + "/health", **kw)
        need(r.status_code == 200, "Health failed")
        data = r.json()
        need(data.get("status") == "ok" and all(data.get(k) == v for k,v in IDENTITY.items()), "Wrong model in /health")
        return data
    def scan(c, url, name, **kw):
        f = spec[name]
        r = c.post(url + "/predict", files={"file":(name,(state / "fixtures" / name).read_bytes())}, **kw)
        need(r.status_code == 200, f"Scan failed: {name} HTTP {r.status_code}")
        body = r.json()
        score = body.get("risk_score")
        need(body["status"] == f[0] and body["mode"] == "static_risk" and body["static_only"] is True,
             "Unexpected decision for " + name)
        expected = f[1]
        need(score is None if expected is None else score is not None and math.isclose(score,expected,abs_tol=1e-6),
             "Unexpected score for " + name)
        return (body["status"],score)
    counts = {}
    with httpx.Client(trust_env=False, follow_redirects=False, timeout=20) as c:
        if kind == "local":
            need(health(c,api).get("auth_required") is True, "Wrong API")
            health(c,mobile)
            need(c.get(desktop + "/_stcore/health").text.strip() == "ok", "Streamlit not ready")
            need(c.get(api + "/history").status_code == 401, "API history must require login")
            user = username or input("Local scanner administrator: ").strip()
            r = c.post(api + "/auth/login", json={"username":user,"password":password or getpass("Local scanner password: ")})
            need(r.status_code == 200, "Local scanner login failed")
            bearer = {"Authorization":"Bearer " + r.json()["access_token"]}
            def last():
                reply = c.get(api + "/history?limit=50", headers=bearer)
                need(reply.status_code == 200, "History unavailable")
                return max((row["id"] for row in reply.json()), default=0)
            try:
                before = last()
                for name in spec:
                    need(scan(c,api,name,headers=bearer) == scan(c,mobile,name), "API/mobile mismatch")
                after = last()
                need(after >= before + len(spec), "Authenticated scans missing from history")
                counts.update(history_before_id=before, history_after_id=after, fixture_uploads=2*len(spec))
            finally:
                r = c.post(api + "/auth/logout", headers=bearer)
                need(r.status_code == 200 and c.get(api + "/history",headers=bearer).status_code == 401, "Logout failed")
        elif kind in ("gateway","public"):
            for method, path in (("GET","/"),("GET","/health"),("GET","/static/mobile.js"),("POST","/predict")):
                r = c.request(method,gate+path)
                need(r.status_code == 401 and r.headers.get("www-authenticate","").lower().startswith("basic"),
                     "Gateway not protected, intercepted or unreachable; stop tunnel")
                if path == "/":
                    need("text/html" in r.headers.get("content-type","") and "Safari" in r.text,
                         "Missing sign-in instructions on the protected mobile page")
            auth = ("demo", password or getpass("Demo gateway password: "))
            def auth_page(path):
                return c.get(gate + path, auth=auth)
            need("auth_required" not in health(c,gate,auth=auth), "Wrong upstream: API exposed")
            page = auth_page("/")
            need(page.status_code == 200 and "/static/mobile.js" in page.text and
                 "camera=(self)" in page.headers.get("permissions-policy","") and
                 "no-store" in page.headers.get("cache-control",""), "Wrong mobile page or headers")
            need(all(auth_page(p).status_code == 200 for p in ("/mobile","/static/mobile.js","/static/mobile.css")), "Missing UI assets")
            for path in ("/admin/users","/history","/auth/login","/_stcore/health","/private-model/shape.ubj"):
                need(auth_page(path).status_code == 404, "Unexpected public route " + path)
            for name in spec:
                scan(c,gate,name,auth=auth)
            counts.update(fixture_uploads=len(spec),anonymous="401",private_routes="404")
        else:
            raise SystemExit("Use local, gateway or public")
    result = dict(status=kind.upper()+"_PASS",utc=datetime.now(timezone.utc).isoformat(),model=IDENTITY,**counts)
    dest = state / (kind + "-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + ".json")
    dest.write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(result["status"], dest)
    return result

def gateway_password():
    pw = getpass("New gateway password (16-64 printable ASCII chars, different from admin): ")
    need(re.fullmatch(r"[!-~]{16,64}", pw) and pw == getpass("Repeat gateway password: "), "Length/characters/confirmation failed")
    return pw

def password_hash(pw):
    r = subprocess.run(["caddy","hash-password","--algorithm","bcrypt","--bcrypt-cost","12"],
                       input=(pw+"\n").encode("ascii"),stdout=subprocess.PIPE,check=True)
    value = r.stdout.decode("ascii").strip()
    need(re.fullmatch(r"\$2[aby]\$12\$[./A-Za-z0-9]{53}",value), "Unexpected bcrypt hash")
    return value

if __name__ == "__main__":
    need(sys.stdin.isatty(), "Use an interactive Windows terminal; never pipe credentials")
    if sys.argv[1:] == ["new-hash"]:
        print(password_hash(gateway_password()))
    elif len(sys.argv) in (2,3):
        check(sys.argv[1], sys.argv[2] if len(sys.argv) == 3 else None)
    else:
        raise SystemExit("Usage: check.py local | gateway | public https://...trycloudflare.com")

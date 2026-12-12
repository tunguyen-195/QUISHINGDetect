"""Install dependencies from the Windows lock and import a privately supplied scanner model."""
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import sys
from zipfile import ZipFile

REPO = Path(__file__).resolve().parents[2]
MODEL = "quishing-scanner-model-1.0.0-private.zip"
HANDOFF = "QUISHINGDetect-model-handoff-private-1.0.0.zip"
BUNDLE = "QUISHINGDetect-demo-Windows-private.zip"
ARCHIVES = {
    MODEL: "fd11e72d8fcbfa569c64236896bb5838cc90d9350b9d92484d82125e60585436",
    HANDOFF: "f73c60d48f3b9a58eb08fc9a7e144fe01cd7ca4dd8679d1de6290ebf13f4998b",
    BUNDLE: "0c04d6bf9468be2224a2c1d1e2f7c1e3b14b58fc659574759154aeeef79b1cc2",
}
IDENTITY = {"mode": "static_risk", "model_id": "qr-url-component-mean-p2b-r1",
            "model_version": "1.0.0", "threshold": 0.5594685201348838}
FIXTURES = {
    "01-url.png": ("below_threshold", 0.1556890360116957),
    "02-url-rotated.jpg": ("below_threshold", 0.1556890360116957),
    "03-text.png": ("non_web", None),
    "04-two-codes.png": ("multiple_qr", None),
    "05-blank.png": ("no_qr", None),
    "06-unsupported-domain.png": ("unsupported_web", None),
}

def need(ok, message):
    if not ok:
        raise SystemExit(message)

def base():
    return Path(os.environ.get("QR_DEMO_BASE") or Path(os.environ["LOCALAPPDATA"]) / "QUISHINGDetect" / "windows-demo").resolve()

def git(*args):
    return subprocess.check_output(["git", "-C", REPO, *args], text=True).strip()

def checked_code():
    need(Path(git("rev-parse", "--show-toplevel")).resolve() == REPO, "Use this release from its own Git clone")
    need(not git("status", "--porcelain", "--untracked-files=all"), "Checkout changed; inspect it or use a fresh clone")
    return git("rev-parse", "HEAD")

def verified_assets():
    options = [REPO / n for n in ARCHIVES if (REPO / n).is_file()]
    need(len(options) == 1, f"Place exactly one supported ZIP beside README.md (normally {MODEL})")
    path = options[0]
    need(not git("ls-files", "--", path.name), "Private ZIP must never be staged or tracked")
    need(path.stat().st_size <= 2_000_000, "Unexpected ZIP size")
    name, data = path.name, path.read_bytes()
    while True:
        need(hashlib.sha256(data).hexdigest() == ARCHIVES[name], f"SHA-256 mismatch: {name}")
        if name == MODEL:
            break
        name = HANDOFF if name == BUNDLE else MODEL
        with ZipFile(io.BytesIO(data)) as z:
            data = z.read(name)
    # The digest above covers every byte of this exact archive. Only extract known data files.
    names = {"private-model/" + n for n in ("components.json","manifest.json","shape.ubj")}
    names.update("fixtures/" + n for n in FIXTURES)
    with ZipFile(io.BytesIO(data)) as z:
        need(len(z.namelist()) == len(names) and set(z.namelist()) == names, "Model files do not match release")
        return path.name, {n: z.read(n) for n in names}

def main():
    need(sys.platform == "win32" and sys.version_info[:2] == (3,11) and struct.calcsize("P") == 8
         and platform.machine().upper() in {"AMD64","X86_64"}, "Use Windows x64 and CPython 3.11 x64")
    for tool in ("git","cloudflared","caddy"):
        need(shutil.which(tool), f"Missing {tool}; follow deploy/windows/README.md")
    commit = checked_code()
    source = ["--index-url", "https://pypi.org/simple"]
    if wheels := os.environ.get("QR_DEMO_WHEELHOUSE"):
        directory = Path(wheels).resolve()
        need(directory.is_dir() and any(directory.glob("*.whl")), "QR_DEMO_WHEELHOUSE must contain Windows Python 3.11 wheels")
        source = ["--no-index", "--find-links", directory.as_uri()]
    root = base()
    need(not root.exists(), "State already exists. To resume use station.ps1; for a new install choose a new QR_DEMO_BASE")
    parent = next(p for p in root.parents if p.exists())
    need(not str(root).startswith("\\\\") and shutil.disk_usage(parent).free >= 4 * 1024**3,
         "Use a local SSD with at least 4 GiB free")
    need(subprocess.run(["git","-C",parent,"rev-parse","--show-toplevel"],stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL).returncode != 0, "Place installation state outside Git")
    archive, assets = verified_assets()
    root.mkdir(parents=True, exist_ok=False)
    state = root / "state"
    for n, blob in assets.items():
        dst = state / n
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(blob)
    python = root / "venv" / "Scripts" / "python.exe"
    subprocess.run([sys.executable,"-I","-m","venv",root/"venv"],check=True)
    subprocess.run([python,"-I","-m","pip","--isolated","--disable-pip-version-check","install",*source,
                    "--only-binary=:all:","--require-hashes","-r","requirements-dev-win311.txt"],cwd=REPO,check=True)
    subprocess.run([python,"-I","-m","pip","check"],cwd=REPO,check=True)
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith(("QUISHING_", "PYTHON", "PYTEST_"))}
    env["PYTHONNOUSERSITE"] = "1"
    subprocess.run([python,"-m","pytest","-q","tests"],cwd=REPO,env=env,check=True)
    need(checked_code() == commit, "Checkout changed during installation")
    receipt = {"status":"LOCAL_INSTALL_PASS","repo":str(REPO),"commit":commit,"archive":archive,
               "archive_sha256":ARCHIVES[archive],"model_zip_sha256":ARCHIVES[MODEL],
               "python":platform.python_version(),"pip_check":"PASS","pytest":"PASS","model":IDENTITY}
    (state/"install.json").write_text(json.dumps(receipt,indent=2,ensure_ascii=True),encoding="ascii")
    print("LOCAL_INSTALL_PASS:", state/"install.json")

if __name__ == "__main__":
    main()

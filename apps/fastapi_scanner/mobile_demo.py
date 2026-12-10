from contextlib import asynccontextmanager
from pathlib import Path

import anyio
from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from apps.fastapi_scanner.model import configured_scanner
from apps.fastapi_scanner.scanner import OFFLINE_SUFFIXES
from apps.fastapi_scanner.upload import BoundRequestBody, get_scanner, mobile_page, scan_upload

STATIC = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(app):
    app.state.scanner = await anyio.to_thread.run_sync(configured_scanner)
    await anyio.to_thread.run_sync(OFFLINE_SUFFIXES, "example.org")
    yield


app = FastAPI(title="Quishing QR Scanner", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.add_middleware(BoundRequestBody)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
@app.get("/mobile")
def home():
    return mobile_page((STATIC / "index.html").read_text(encoding="utf-8"))


@app.get("/health")
def health(request: Request):
    return {"status": "ok", **get_scanner(request).info()}


@app.post("/predict")
async def predict(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return await scan_upload(request)

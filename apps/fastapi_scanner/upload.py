from __future__ import annotations

import logging

import anyio
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.datastructures import Headers, UploadFile

from apps.fastapi_scanner.scanner import MAX_IMAGE_BYTES, ImageInputError, ScannerService

LOGGER = logging.getLogger(__name__)
MAX_REQUEST_BYTES = MAX_IMAGE_BYTES + 16 * 1024
INFERENCE_LIMITER = anyio.CapacityLimiter(4)


class BoundRequestBody:
    """Apply a byte cap before the multipart parser allocates upload storage."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in {"POST", "PATCH"}:
            await self.app(scope, receive, send)
            return
        limit = MAX_REQUEST_BYTES if scope["path"] == "/predict" else 16 * 1024
        size = Headers(scope=scope).get("content-length")
        if size is not None and (not size.isascii() or not size.isdecimal() or len(size) > 12):
            await JSONResponse({"detail": "invalid_content_length"}, 400)(scope, receive, send)
            return
        if size is not None and int(size) > limit:
            await JSONResponse({"detail": "request_too_large"}, 413)(scope, receive, send)
            return
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > limit:
                await JSONResponse({"detail": "request_too_large"}, 413)(scope, receive, send)
                return
            body.extend(chunk)
            if not message.get("more_body", False):
                break
        sent = False

        async def replay():
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, replay, send)


def get_scanner(request: Request) -> ScannerService:
    return request.app.state.scanner


async def scan_upload(request: Request) -> dict[str, object]:
    if not request.headers.get("content-type", "").lower().startswith("multipart/form-data;"):
        raise HTTPException(415, "multipart_required")
    try:
        async with request.form(max_files=1, max_fields=0) as form:
            file = form.get("file")
            if not isinstance(file, UploadFile) or len(form) != 1:
                raise HTTPException(422, "expected_one_image")
            content = await file.read(MAX_IMAGE_BYTES + 1)
    except HTTPException:
        raise
    except (ValueError, OSError):
        raise HTTPException(400, "invalid_multipart") from None
    try:
        result = await anyio.to_thread.run_sync(get_scanner(request).scan, content, limiter=INFERENCE_LIMITER)
    except ImageInputError as exc:
        raise HTTPException(exc.status_code, exc.code) from None
    except Exception as exc:
        LOGGER.error("Scanner request failed: %s", type(exc).__name__)
        raise HTTPException(503, "scanner_unavailable") from None
    return result.response()


def mobile_page(template: str) -> HTMLResponse:
    return HTMLResponse(template, headers={
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": "camera=(self), microphone=(), geolocation=()",
        "Content-Security-Policy": (
            "default-src 'none'; style-src 'self'; script-src 'self'; "
            "connect-src 'self'; img-src 'self' blob:; media-src 'self' blob:; "
            "form-action 'none'; frame-ancestors 'none'; base-uri 'none'"
        ),
    })

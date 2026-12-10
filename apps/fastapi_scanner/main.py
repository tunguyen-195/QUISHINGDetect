from __future__ import annotations

from collections import deque
from contextlib import asynccontextmanager
from threading import Lock
from time import monotonic

import anyio
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from apps.fastapi_scanner.auth import admin_user, bearer_token, current_user
from apps.fastapi_scanner.database import (
    authenticate_user,
    create_session,
    create_user,
    init_database,
    list_audit_logs,
    list_history,
    list_users,
    record_scan,
    revoke_session,
    update_user,
    write_audit_log,
)
from apps.fastapi_scanner.model import configured_scanner
from apps.fastapi_scanner.scanner import OFFLINE_SUFFIXES
from apps.fastapi_scanner.upload import BoundRequestBody, get_scanner, scan_upload


@asynccontextmanager
async def lifespan(app):
    app.state.scanner = await anyio.to_thread.run_sync(configured_scanner)
    await anyio.to_thread.run_sync(init_database)
    await anyio.to_thread.run_sync(OFFLINE_SUFFIXES, "example.org")
    yield

app = FastAPI(title="Quishing QR Scanner API", version="1.0.0", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(BoundRequestBody)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
login_attempts = deque()
login_lock = Lock()


@app.exception_handler(RequestValidationError)
async def invalid_input(_request: Request, _error: RequestValidationError):
    return JSONResponse({"detail": "invalid_input"}, status_code=422)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


class CreateUserRequest(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=12, max_length=200)
    role: str = Field(default="analyst", pattern="^(admin|analyst)$")
    display_name: str | None = Field(default=None, max_length=160)


class UpdateUserRequest(BaseModel):
    is_active: bool | None = None
    role: str | None = Field(default=None, pattern="^(admin|analyst)$")
    password: str | None = Field(default=None, min_length=12, max_length=200)


@app.get("/health")
def health(request: Request) -> dict[str, object]:
    return {"status": "ok", "auth_required": True, **get_scanner(request).info()}


@app.post("/auth/login")
def login(payload: LoginRequest, response: Response) -> dict[str, object]:
    with login_lock:
        now = monotonic()
        while login_attempts and login_attempts[0] <= now - 60:
            login_attempts.popleft()
        if len(login_attempts) >= 12:
            raise HTTPException(429, "Too many login attempts", headers={"Retry-After": "60"})
        login_attempts.append(now)
    user = authenticate_user(payload.username, payload.password)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid username or password")
    token, expires_at = create_session(int(user["id"]))
    write_audit_log(int(user["id"]), "login", "user", str(user["id"]))
    response.headers["Cache-Control"] = "no-store"
    return {"access_token": token, "token_type": "bearer", "expires_at": expires_at, "user": user}


@app.post("/auth/logout")
def logout(request: Request) -> dict[str, object]:
    user = current_user(request)
    token = bearer_token(request)
    if token:
        revoke_session(token)
    write_audit_log(int(user["id"]), "logout", "user", str(user["id"]))
    return {"ok": True}


@app.get("/auth/me")
def me(request: Request) -> dict[str, object]:
    return current_user(request)


@app.get("/history")
def history(request: Request, limit: int = Query(default=100, ge=1, le=500)) -> list[dict[str, object]]:
    user = current_user(request)
    return list_history(None if user["role"] == "admin" else int(user["id"]), limit)


@app.get("/admin/users")
def users(request: Request, limit: int = Query(default=100, ge=1, le=500)) -> list[dict[str, object]]:
    admin_user(request)
    return list_users(limit)


@app.post("/admin/users", status_code=201)
def add_user(payload: CreateUserRequest, request: Request) -> dict[str, object]:
    actor = admin_user(request)
    try:
        user = create_user(payload.username, payload.password, payload.role, payload.display_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    write_audit_log(int(actor["id"]), "create_user", "user", str(user["id"]))
    return user


@app.patch("/admin/users/{user_id}")
def edit_user(user_id: int, payload: UpdateUserRequest, request: Request) -> dict[str, object]:
    actor = admin_user(request)
    try:
        user = update_user(user_id, is_active=payload.is_active, role=payload.role, password=payload.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    write_audit_log(int(actor["id"]), "update_user", "user", str(user_id))
    return user


@app.get("/admin/audit-logs")
def audit_logs(request: Request, limit: int = Query(default=100, ge=1, le=500)) -> list[dict[str, object]]:
    admin_user(request)
    return list_audit_logs(limit)


@app.post("/predict")
async def predict(request: Request, response: Response) -> dict[str, object]:
    user = await anyio.to_thread.run_sync(current_user, request)
    result = await scan_upload(request)
    result["history_id"] = await anyio.to_thread.run_sync(record_scan, int(user["id"]), result)
    response.headers["Cache-Control"] = "no-store"
    return result

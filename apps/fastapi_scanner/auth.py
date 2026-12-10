from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request, status

from apps.fastapi_scanner.database import user_from_token


def bearer_token(request: Request) -> str | None:
    value = request.headers.get("Authorization", "")
    scheme, _, token = value.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def optional_current_user(request: Request) -> dict[str, Any] | None:
    token = bearer_token(request)
    return user_from_token(token) if token else None


def current_user(request: Request) -> dict[str, Any]:
    user = optional_current_user(request)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def admin_user(request: Request) -> dict[str, Any]:
    user = current_user(request)
    if user.get("role") != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrator role required")
    return user

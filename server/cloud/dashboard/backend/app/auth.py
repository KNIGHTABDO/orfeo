"""Single-user cookie session auth with constant-time check and IP rate limiting."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from . import config

router = APIRouter(prefix="/api/auth", tags=["auth"])

COOKIE_NAME = "orfeo_studio_session"
SESSION_TTL = 30 * 24 * 3600
RATE_WINDOW = 300
RATE_LIMIT = 10

_failures: dict[str, deque[float]] = defaultdict(deque)


def _sign(payload: str) -> str:
    mac = hmac.new(
        config.DASHBOARD_SECRET_KEY.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload}.{mac}"


def make_session_token() -> str:
    exp = int(time.time()) + SESSION_TTL
    nonce = secrets.token_hex(12)
    return _sign(f"{exp}:{nonce}")


def verify_session_token(token: str | None) -> bool:
    if not token or "." not in token:
        return False
    payload, sig = token.rsplit(".", 1)
    expected = hmac.new(
        config.DASHBOARD_SECRET_KEY.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return False
    try:
        exp = int(payload.split(":", 1)[0])
    except ValueError:
        return False
    return exp > int(time.time()) and exp - SESSION_TTL >= _signed_out_at()


def _signed_out_file():
    return config.DASHBOARD_DATA / "signed_out_at"


def _signed_out_at() -> int:
    """Sessions issued before the last sign-out are dead, so a copied cookie does not survive it."""
    try:
        return int(_signed_out_file().read_text())
    except (OSError, ValueError):
        return 0


def require_auth(request: Request) -> None:
    token = request.cookies.get(COOKIE_NAME)
    if not verify_session_token(token):
        raise HTTPException(status_code=401, detail="Authentication required")


def _client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


class LoginBody(BaseModel):
    password: str


@router.get("/me")
def me(request: Request):
    return {"authenticated": verify_session_token(request.cookies.get(COOKIE_NAME))}


@router.post("/login")
def login(body: LoginBody, request: Request, response: Response):
    ip = _client_ip(request)
    now = time.time()
    q = _failures[ip]
    while q and now - q[0] > RATE_WINDOW:
        q.popleft()
    if len(q) >= RATE_LIMIT:
        raise HTTPException(status_code=429, detail="Too many failed attempts. Wait 5 minutes.")

    if not config.DASHBOARD_PASSWORD:
        raise HTTPException(status_code=500, detail="DASHBOARD_PASSWORD is not configured.")

    if not hmac.compare_digest(body.password.encode("utf-8"), config.DASHBOARD_PASSWORD.encode("utf-8")):
        q.append(now)
        raise HTTPException(status_code=401, detail="Invalid password")

    q.clear()
    token = make_session_token()
    is_https = request.headers.get("x-forwarded-proto", "https") == "https"
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL,
        httponly=True,
        secure=is_https,
        samesite="lax",
        path="/",
    )
    return {"ok": True}


@router.post("/logout")
def logout(request: Request, response: Response):
    if verify_session_token(request.cookies.get(COOKIE_NAME)):
        _signed_out_file().write_text(str(int(time.time()) + 1))
    response.delete_cookie(key=COOKIE_NAME, path="/")
    return {"ok": True}

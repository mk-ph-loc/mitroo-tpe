"""Προστασία σελίδων (FR-AUTH-02/04, NFR-06): σύνδεση, αδράνεια, CSRF, ασφαλείς ανακατευθύνσεις.

Πολιτική **default-deny**: κάθε διαδρομή απαιτεί σύνδεση εκτός από τις `PUBLIC_*`.
"""

from __future__ import annotations

import hmac
import secrets
import time
from collections.abc import Awaitable, Callable
from urllib.parse import quote, urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import Settings
from app.services.auth import current_password_hash, password_fingerprint

SESSION_COOKIE = "mitroo_session"
PUBLIC_PATHS = {"/health", "/login", "/favicon.ico"}
PUBLIC_PREFIXES = ("/static/",)
PUBLIC_QR_PREFIX = "/qr/"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
CSRF_FIELD = "csrf_token"
CSRF_HEADER = "x-csrf-token"

# Κλειδιά στο υπογεγραμμένο cookie του session.
K_USER, K_SEEN, K_FINGERPRINT, K_CSRF = "uid", "seen", "pwf", "csrf"


def _same(a: str, b: str) -> bool:
    """Σύγκριση σταθερού χρόνου (σε bytes — δέχεται και μη ASCII είσοδο)."""
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def now() -> float:
    """Ρολόι (wall time) — αντικαθίσταται στα τεστ."""
    return time.time()


def is_public(path: str, settings: Settings) -> bool:
    if path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES):
        return True
    return settings.app.public_qr and path.startswith(PUBLIC_QR_PREFIX)


def is_authenticated(request: Request) -> bool:
    return bool(request.session.get(K_USER))


def csrf_token(request: Request) -> str:
    """Token CSRF του session (δημιουργείται την πρώτη φορά)."""
    token = request.session.get(K_CSRF)
    if not token:
        token = secrets.token_urlsafe(32)
        request.session[K_CSRF] = token
    return str(token)


def safe_next(target: str | None) -> str:
    """Μόνο τοπικές διαδρομές (όχι open redirect): «/x?y» ναι, «//host», «http://…» όχι."""
    if not target or not target.startswith("/") or target.startswith(("//", "/\\")):
        return "/"
    parts = urlsplit(target)
    if parts.scheme or parts.netloc:
        return "/"
    return target


def login_session(request: Request, username: str, stored_hash: str | None) -> None:
    """Νέο session μετά από επιτυχή σύνδεση (καθαρίζει το παλιό — όχι session fixation)."""
    request.session.clear()
    request.session.update(
        {
            K_USER: username,
            K_SEEN: now(),
            K_FINGERPRINT: password_fingerprint(stored_hash),
            K_CSRF: secrets.token_urlsafe(32),
        }
    )


def logout_session(request: Request) -> None:
    request.session.clear()


async def csrf_protect(request: Request) -> None:
    """Εξάρτηση εφαρμογής: έλεγχος CSRF σε κάθε μη ασφαλή μέθοδο (φόρμα ή header HTMX)."""
    if request.method in SAFE_METHODS:
        return
    sent = request.headers.get(CSRF_HEADER)
    if not sent:
        content_type = request.headers.get("content-type", "")
        if content_type.startswith(("application/x-www-form-urlencoded", "multipart/form-data")):
            form = await request.form()
            value = form.get(CSRF_FIELD)
            sent = value if isinstance(value, str) else None
    expected = request.session.get(K_CSRF)
    if not sent or not expected or not _same(str(sent), str(expected)):
        raise HTTPException(status_code=403, detail="Μη έγκυρο αίτημα (CSRF). Ανανεώστε τη σελίδα.")


def _unauthorized(request: Request, expired: bool) -> Response:
    target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    login_url = "/login?next=" + quote(target, safe="")
    if expired:
        login_url += "&expired=1"
    if request.headers.get("hx-request") == "true":
        return Response(status_code=401, headers={"HX-Redirect": login_url})
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": "Απαιτείται σύνδεση"}, status_code=401)
    return RedirectResponse(login_url, status_code=303)


class AuthMiddleware(BaseHTTPMiddleware):
    """Ελέγχει σύνδεση, αδράνεια και αλλαγή κωδικού σε κάθε αίτημα (πίσω από SessionMiddleware)."""

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        settings: Settings = request.app.state.settings
        session = request.session
        public = is_public(request.url.path, settings)
        expired = False

        if session.get(K_USER):
            idle = now() - float(session.get(K_SEEN, 0))
            if idle > settings.app.session_minutes * 60:
                session.clear()
                expired = True
            elif not public:
                fingerprint = await run_in_threadpool(_current_fingerprint, request)
                if not _same(fingerprint, str(session.get(K_FINGERPRINT, ""))):
                    session.clear()  # ο κωδικός άλλαξε σε άλλη συνεδρία ή με reset
                    expired = True
                else:
                    session[K_SEEN] = now()

        if not public and not session.get(K_USER):
            return _unauthorized(request, expired)
        return await call_next(request)


def _current_fingerprint(request: Request) -> str:
    with request.app.state.session_factory() as db:
        return password_fingerprint(current_password_hash(db, request.app.state.settings))


# ── Headers ασφαλείας (NFR-02, NFR-06 — ADR-0011) ──

CONTENT_SECURITY_POLICY = "; ".join(
    (
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        "font-src 'self'",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
}


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Προσθέτει CSP κ.λπ. σε κάθε απάντηση: ο browser αρνείται κάθε εξωτερικό πόρο."""

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response

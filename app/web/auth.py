"""Σύνδεση, αποσύνδεση, αλλαγή κωδικού (FR-AUTH-01..03)."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.config import Settings
from app.services.auth import (
    LoginThrottle,
    PasswordPolicyError,
    authenticate,
    current_password_hash,
    rehash_if_needed,
    set_password,
    verify_password,
)
from app.web.deps import get_db, get_settings_dep, render
from app.web.security import is_authenticated, login_session, logout_session, safe_next

router = APIRouter()
log = logging.getLogger("app.auth")

Db = Annotated[Session, Depends(get_db)]
Cfg = Annotated[Settings, Depends(get_settings_dep)]


def _throttle(request: Request) -> LoginThrottle:
    throttle: LoginThrottle = request.app.state.login_throttle
    return throttle


def _client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("/login", response_class=HTMLResponse)
def login_form(request: Request, next: str = "/", expired: int = 0) -> Response:
    if is_authenticated(request):
        return RedirectResponse(safe_next(next), status_code=303)
    message = "Η σύνδεση έληξε. Συνδεθείτε ξανά." if expired else None
    return render(request, "auth/login.html", {"next": safe_next(next), "message": message})


@router.post("/login", response_class=HTMLResponse)
def login_submit(
    request: Request,
    db: Db,
    settings: Cfg,
    username: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
    next: Annotated[str, Form()] = "/",
) -> Response:
    key = _client_key(request)
    throttle = _throttle(request)
    target = safe_next(next)
    wait = throttle.blocked_for(key)
    if wait:
        minutes = (wait + 59) // 60
        log.warning("Σύνδεση: μπλοκαρισμένη διεύθυνση %s (%s″)", key, wait)
        return render(
            request,
            "auth/login.html",
            {"next": target, "error": f"Πολλές αποτυχημένες προσπάθειες. Δοκιμάστε σε {minutes}′."},
            status_code=429,
        )
    if not authenticate(db, settings, username, password):
        throttle.failure(key)
        log.warning("Σύνδεση: αποτυχία από %s", key)
        return render(
            request,
            "auth/login.html",
            {"next": target, "error": "Λάθος όνομα χρήστη ή κωδικός.", "username": username},
            status_code=401,
        )
    throttle.success(key)
    stored = current_password_hash(db, settings)
    assert stored is not None
    rehash_if_needed(db, stored, password)
    db.commit()
    login_session(request, settings.admin.username, current_password_hash(db, settings))
    log.info("Σύνδεση: επιτυχία από %s", key)
    return RedirectResponse(target, status_code=303)


@router.post("/logout")
def logout(request: Request) -> Response:
    logout_session(request)
    return RedirectResponse("/login", status_code=303)


@router.get("/settings/password", response_class=HTMLResponse)
def password_form(request: Request) -> Response:
    return render(request, "auth/password.html")


@router.post("/settings/password", response_class=HTMLResponse)
def password_submit(
    request: Request,
    db: Db,
    settings: Cfg,
    current: Annotated[str, Form()] = "",
    new: Annotated[str, Form()] = "",
    confirm: Annotated[str, Form()] = "",
) -> Response:
    def fail(message: str) -> Response:
        return render(request, "auth/password.html", {"error": message}, status_code=400)

    if not verify_password(current_password_hash(db, settings), current):
        return fail("Ο τρέχων κωδικός δεν είναι σωστός.")
    if new != confirm:
        return fail("Ο νέος κωδικός και η επιβεβαίωση δεν ταιριάζουν.")
    try:
        new_hash = set_password(db, settings, new, origin="ui")
    except PasswordPolicyError as exc:
        return fail(str(exc))
    db.commit()
    # Η τρέχουσα συνεδρία μένει ενεργή· όλες οι άλλες ακυρώνονται (άλλο αποτύπωμα).
    login_session(request, settings.admin.username, new_hash)
    log.info("Αλλαγή κωδικού διαχειριστή από το UI")
    return render(request, "auth/password.html", {"success": "Ο κωδικός άλλαξε."})

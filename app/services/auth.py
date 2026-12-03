"""Λογαριασμός μοναδικού διαχειριστή (FR-AUTH-01..03, ADR-0010).

Ο hash του κωδικού (argon2) αποθηκεύεται στη βάση (`setting: auth.password_hash`).
Το `admin.password_hash` των ρυθμίσεων χρησιμοποιείται μόνο αν δεν έχει οριστεί ακόμη στη βάση.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import secrets
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import AuditLog, Setting

PASSWORD_HASH_KEY = "auth.password_hash"
MIN_PASSWORD_LENGTH = 10
PLACEHOLDER_HASHES = {"", "CHANGE-ME"}

_hasher = PasswordHasher()
# Hash «ψεύτικου» κωδικού: κάνουμε verify ακόμη και όταν δεν υπάρχει λογαριασμός,
# ώστε ο χρόνος απάντησης να μη φανερώνει κάτι.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


class PasswordPolicyError(ValueError):
    """Ο νέος κωδικός δεν πληροί την πολιτική."""


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored_hash: str | None, password: str) -> bool:
    """Σταθερού χρόνου έλεγχος· `False` για κενό/άκυρο hash."""
    if not stored_hash or stored_hash in PLACEHOLDER_HASHES:
        with contextlib.suppress(VerificationError):
            _hasher.verify(_DUMMY_HASH, password)
        return False
    try:
        return _hasher.verify(stored_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def validate_new_password(password: str, *, username: str = "") -> None:
    """Πολιτική: ≥ 10 χαρακτήρες, όχι μόνο κενά, όχι ίδιος με το όνομα χρήστη."""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise PasswordPolicyError(
            f"Ο κωδικός πρέπει να έχει τουλάχιστον {MIN_PASSWORD_LENGTH} χαρακτήρες."
        )
    if not password.strip():
        raise PasswordPolicyError("Ο κωδικός δεν μπορεί να είναι μόνο κενά.")
    if username and password.casefold() == username.casefold():
        raise PasswordPolicyError("Ο κωδικός δεν μπορεί να είναι ίδιος με το όνομα χρήστη.")


def generate_password() -> str:
    """Τυχαίος κωδικός για την εγκατάσταση (~ 96 bit)."""
    return secrets.token_urlsafe(12)


def current_password_hash(session: Session, settings: Settings) -> str | None:
    """Ενεργός hash: από τη βάση, αλλιώς από τις ρυθμίσεις, αλλιώς `None` (δεν έχει οριστεί)."""
    row = session.get(Setting, PASSWORD_HASH_KEY)
    if row is not None and isinstance(row.value_json, str) and row.value_json:
        return row.value_json
    configured = settings.admin.password_hash.get_secret_value()
    return None if configured in PLACEHOLDER_HASHES else configured


def password_fingerprint(stored_hash: str | None) -> str:
    """Σύντομο αποτύπωμα του hash: μπαίνει στο session ώστε η αλλαγή κωδικού να ακυρώνει
    όλες τις άλλες συνδέσεις. Δεν αποκαλύπτει τον hash."""
    return hashlib.sha256((stored_hash or "").encode()).hexdigest()[:16]


def authenticate(session: Session, settings: Settings, username: str, password: str) -> bool:
    """Σωστό όνομα χρήστη ΚΑΙ κωδικός (ο έλεγχος κωδικού γίνεται πάντα, για σταθερό χρόνο)."""
    ok_password = verify_password(current_password_hash(session, settings), password)
    ok_user = hmac.compare_digest(
        username.strip().casefold().encode(), settings.admin.username.casefold().encode()
    )
    return ok_password and ok_user


def set_password(session: Session, settings: Settings, new_password: str, *, origin: str) -> str:
    """Ορίζει νέο κωδικό (πολιτική + argon2) και γράφει audit — **χωρίς** τον hash.

    Δεν κάνει commit. Επιστρέφει τον νέο hash.
    """
    validate_new_password(new_password, username=settings.admin.username)
    new_hash = hash_password(new_password)
    row = session.get(Setting, PASSWORD_HASH_KEY)
    if row is None:
        session.add(Setting(key=PASSWORD_HASH_KEY, value_json=new_hash))
    else:
        row.value_json = new_hash
    session.add(
        AuditLog(
            entity="auth",
            entity_id=settings.admin.username,
            action="password_set",
            after_json={"origin": origin},
        )
    )
    return new_hash


def rehash_if_needed(session: Session, stored_hash: str, password: str) -> None:
    """Αναβάθμιση παραμέτρων argon2 μετά από επιτυχή σύνδεση (αν άλλαξαν οι προεπιλογές)."""
    if _hasher.check_needs_rehash(stored_hash):
        row = session.get(Setting, PASSWORD_HASH_KEY)
        new_hash = hash_password(password)
        if row is None:
            session.add(Setting(key=PASSWORD_HASH_KEY, value_json=new_hash))
        else:
            row.value_json = new_hash


@dataclass
class LoginThrottle:
    """Περιορισμός αποτυχημένων προσπαθειών ανά διεύθυνση (στη μνήμη της διεργασίας)."""

    max_failures: int = 5
    window_seconds: float = 15 * 60
    clock: Callable[[], float] = time.monotonic
    _failures: dict[str, deque[float]] = field(default_factory=dict)

    def _recent(self, key: str) -> deque[float]:
        q = self._failures.setdefault(key, deque())
        limit = self.clock() - self.window_seconds
        while q and q[0] < limit:
            q.popleft()
        return q

    def blocked_for(self, key: str) -> int:
        """Δευτερόλεπτα μέχρι να επιτραπεί νέα προσπάθεια (0 = επιτρέπεται)."""
        q = self._recent(key)
        if len(q) < self.max_failures:
            return 0
        return max(1, int(q[0] + self.window_seconds - self.clock()))

    def failure(self, key: str) -> None:
        self._recent(key).append(self.clock())

    def success(self, key: str) -> None:
        self._failures.pop(key, None)

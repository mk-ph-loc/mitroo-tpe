"""Τεστ υπηρεσίας λογαριασμού (M1-T06 · FR-AUTH-01, FR-AUTH-03)."""

from pathlib import Path

import pytest
from argon2 import PasswordHasher
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, load_settings
from app.db.models import AuditLog, Setting
from app.services.auth import (
    PASSWORD_HASH_KEY,
    LoginThrottle,
    PasswordPolicyError,
    authenticate,
    current_password_hash,
    generate_password,
    hash_password,
    password_fingerprint,
    rehash_if_needed,
    set_password,
    validate_new_password,
    verify_password,
)

PW = "σωστό-άλογο-42"


def test_hash_is_argon2_and_verifies() -> None:
    """FR-AUTH-01: αποθήκευση ως argon2 hash, ποτέ σε απλό κείμενο."""
    h = hash_password(PW)
    assert h.startswith("$argon2id$") and PW not in h
    assert verify_password(h, PW)
    assert not verify_password(h, PW + "x")


@pytest.mark.parametrize("stored", [None, "", "CHANGE-ME", "not-a-hash"])
def test_verify_rejects_missing_or_invalid_hash(stored: str | None) -> None:
    assert not verify_password(stored, PW)


@pytest.mark.parametrize(
    ("password", "message"),
    [("short", "10"), (" " * 12, "κενά"), ("Administrator", None)],
)
def test_password_policy(password: str, message: str | None) -> None:
    """Πολιτική κωδικού: μήκος, όχι μόνο κενά, όχι ίδιος με το όνομα χρήστη."""
    if message is None:
        with pytest.raises(PasswordPolicyError, match="όνομα χρήστη"):
            validate_new_password(password, username="administrator")
    else:
        with pytest.raises(PasswordPolicyError, match=message):
            validate_new_password(password)


def test_generated_password_is_valid() -> None:
    pw = generate_password()
    validate_new_password(pw, username="admin")
    assert generate_password() != pw


def test_set_password_stores_hash_and_audits_without_it(
    session: Session, settings: Settings
) -> None:
    """FR-AUTH-03 / FR-SYS-05: ο hash στη βάση· το audit δεν περιέχει hash ή κωδικό."""
    with session.begin():
        new_hash = set_password(session, settings, PW, origin="cli")
    assert session.get(Setting, PASSWORD_HASH_KEY).value_json == new_hash  # type: ignore[union-attr]
    audit = session.scalars(select(AuditLog)).one()
    assert (audit.entity, audit.action, audit.after_json) == (
        "auth",
        "password_set",
        {"origin": "cli"},
    )
    assert audit.before_json is None
    assert authenticate(session, settings, "admin", PW)
    assert authenticate(session, settings, " ADMIN ", PW)  # όνομα χωρίς διάκριση πεζών/κενών
    assert not authenticate(session, settings, "root", PW)


def test_config_hash_is_fallback_db_wins(session: Session, config_file: Path) -> None:
    """ADR-0010: χωρίς εγγραφή στη βάση ισχύει το admin.password_hash του config."""
    cfg_hash = hash_password("από-το-config-1")
    s = load_settings(config_file, admin={"username": "admin", "password_hash": cfg_hash})
    assert current_password_hash(session, s) == cfg_hash
    assert authenticate(session, s, "admin", "από-το-config-1")
    set_password(session, s, PW, origin="ui")
    session.commit()
    assert not authenticate(session, s, "admin", "από-το-config-1")
    assert authenticate(session, s, "admin", PW)


def test_no_password_configured(session: Session, settings: Settings) -> None:
    assert current_password_hash(session, settings) is None
    assert not authenticate(session, settings, "admin", "")


def test_fingerprint_changes_with_hash() -> None:
    a, b = hash_password(PW), hash_password(PW)
    assert password_fingerprint(a) != password_fingerprint(b)
    assert len(password_fingerprint(a)) == 16 and a not in password_fingerprint(a)


def test_rehash_weak_parameters(session: Session, settings: Settings) -> None:
    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash(PW)
    session.add(Setting(key=PASSWORD_HASH_KEY, value_json=weak))
    session.commit()
    rehash_if_needed(session, weak, PW)
    session.commit()
    stored = current_password_hash(session, settings)
    assert stored != weak and verify_password(stored, PW)


def test_login_throttle_window() -> None:
    clock = [1000.0]
    t = LoginThrottle(max_failures=3, window_seconds=60, clock=lambda: clock[0])
    for _ in range(3):
        assert t.blocked_for("ip") == 0
        t.failure("ip")
    assert 0 < t.blocked_for("ip") <= 60
    assert t.blocked_for("other") == 0
    clock[0] += 61
    assert t.blocked_for("ip") == 0
    t.failure("ip")
    t.success("ip")
    assert t.blocked_for("ip") == 0

"""Αντίγραφα ασφαλείας βάσης και αρχείων (docs/08 §6, FR-SYS-02 στο M9).

Ένα αντίγραφο = φάκελος `<backups>/YYYY-MM-DD_HHMMSS[_label]/` με:
`mitroo.db` (online backup του SQLite — ασφαλές ενώ τρέχει η εφαρμογή), `files.tar.gz`
(αν υπάρχει ο φάκελος αρχείων) και `manifest.json` (έκδοση, revision σχήματος, sha256).
Δημιουργείται σε προσωρινό φάκελο και μετονομάζεται στο τέλος (ποτέ μισό αντίγραφο).

Διατήρηση: τα **αυτόματα** (χωρίς label) — το νεότερο ανά ημέρα για `keep_daily` ημέρες
και το νεότερο ανά εβδομάδα ISO για `keep_weekly` εβδομάδες· τα **με label** (π.χ. πριν
από ενημέρωση) — τα `KEEP_LABELED` νεότερα.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import tarfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app import __version__
from app.config import Settings

DB_NAME = "mitroo.db"
FILES_ARCHIVE = "files.tar.gz"
MANIFEST = "manifest.json"
KEEP_LABELED = 5
_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})_(\d{6})(?:_([A-Za-z0-9.\-]+))?$")
_LABEL = re.compile(r"^[A-Za-z0-9.\-]{1,40}$")


class BackupError(RuntimeError):
    """Αποτυχία δημιουργίας/επαναφοράς αντιγράφου."""


@dataclass(frozen=True)
class BackupInfo:
    path: Path
    created: datetime  # UTC
    label: str | None

    @property
    def name(self) -> str:
        return self.path.name


@contextmanager
def _db(target: str | Path, uri: bool = False) -> Iterator[sqlite3.Connection]:
    """Σύνδεση SQLite που πάντα κλείνει (το `with sqlite3.connect()` κάνει μόνο commit)."""
    conn = sqlite3.connect(target, uri=uri)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def schema_revision(db_path: Path) -> str | None:
    """Alembic revision της βάσης (ή None αν δεν υπάρχει/δεν έχει σχήμα)."""
    if not db_path.is_file():
        return None
    with _db(f"file:{db_path}?mode=ro", uri=True) as conn:
        try:
            row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        except sqlite3.DatabaseError:
            return None
    return str(row[0]) if row else None


def parse_name(name: str) -> tuple[datetime, str | None] | None:
    m = _NAME.match(name)
    if not m:
        return None
    created = datetime.strptime(f"{m.group(1)}_{m.group(2)}", "%Y-%m-%d_%H%M%S").replace(tzinfo=UTC)
    return created, m.group(3)


def list_backups(backups_dir: Path) -> list[BackupInfo]:
    """Ολοκληρωμένα αντίγραφα (με manifest), νεότερο πρώτο."""
    if not backups_dir.is_dir():
        return []
    found = []
    for child in backups_dir.iterdir():
        parsed = parse_name(child.name)
        if parsed and child.is_dir() and (child / MANIFEST).is_file():
            found.append(BackupInfo(child, parsed[0], parsed[1]))
    return sorted(found, key=lambda b: b.created, reverse=True)


def create_backup(
    settings: Settings, label: str | None = None, now: datetime | None = None
) -> BackupInfo:
    """Νέο αντίγραφο βάσης + αρχείων. `label` μόνο λατινικά/ψηφία/`.-` (π.χ. `pre-v0.2.0`)."""
    if label is not None and not _LABEL.match(label):
        raise BackupError(f"Μη έγκυρη ετικέτα αντιγράφου: {label!r}")
    db_path = settings.paths.db
    if not db_path.is_file():
        raise BackupError(f"Δεν υπάρχει βάση για αντίγραφο: {db_path}")
    now = (now or datetime.now(UTC)).astimezone(UTC)
    name = now.strftime("%Y-%m-%d_%H%M%S") + (f"_{label}" if label else "")
    root = settings.paths.backups
    root.mkdir(parents=True, exist_ok=True)
    final = root / name
    if final.exists():
        raise BackupError(f"Υπάρχει ήδη αντίγραφο {final}")
    tmp = root / f".tmp-{name}"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    try:
        target = tmp / DB_NAME
        with _db(db_path) as src, _db(target) as dst:
            src.backup(dst)
        with _db(target) as check:
            result = check.execute("PRAGMA integrity_check").fetchone()
        if not result or result[0] != "ok":
            raise BackupError(f"Έλεγχος ακεραιότητας αντιγράφου: {result}")
        manifest: dict[str, Any] = {
            "created": now.isoformat(),
            "label": label,
            "app_version": __version__,
            "schema_revision": schema_revision(target),
            "db": {"file": DB_NAME, "bytes": target.stat().st_size, "sha256": _sha256(target)},
            "files": None,
        }
        files_dir = settings.paths.files
        if files_dir.is_dir():
            archive = tmp / FILES_ARCHIVE
            with tarfile.open(archive, "w:gz") as tar:
                tar.add(files_dir, arcname="files")
            manifest["files"] = {
                "file": FILES_ARCHIVE,
                "bytes": archive.stat().st_size,
                "sha256": _sha256(archive),
            }
        (tmp / MANIFEST).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tmp.rename(final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return BackupInfo(final, now, label)


def select_to_keep(backups: list[BackupInfo], keep_daily: int, keep_weekly: int) -> set[Path]:
    """Ποια αντίγραφα κρατούνται (καθαρή συνάρτηση — βλ. docstring της μονάδας)."""
    keep: set[Path] = set()
    auto = sorted((b for b in backups if not b.label), key=lambda b: b.created, reverse=True)
    labeled = sorted((b for b in backups if b.label), key=lambda b: b.created, reverse=True)
    days: list[str] = []
    for b in auto:
        day = b.created.strftime("%Y-%m-%d")
        if day not in days and len(days) < keep_daily:
            days.append(day)
            keep.add(b.path)
    weeks: list[tuple[int, int]] = []
    for b in auto:
        iso = b.created.isocalendar()
        week = (iso.year, iso.week)
        if week not in weeks and len(weeks) < keep_weekly:
            weeks.append(week)
            keep.add(b.path)
    keep.update(b.path for b in labeled[:KEEP_LABELED])
    return keep


def prune_backups(settings: Settings) -> list[Path]:
    """Διαγράφει όσα αντίγραφα δεν κρατούνται· επιστρέφει τα διαγραμμένα."""
    backups = list_backups(settings.paths.backups)
    keep = select_to_keep(backups, settings.backup.keep_daily, settings.backup.keep_weekly)
    removed = [b.path for b in backups if b.path not in keep]
    for path in removed:
        shutil.rmtree(path)
    # μισά αντίγραφα από διακοπή
    for leftover in settings.paths.backups.glob(".tmp-*"):
        shutil.rmtree(leftover, ignore_errors=True)
    return removed


def verify_backup(backup_dir: Path) -> dict[str, Any]:
    """Ελέγχει τα sha256 του manifest· επιστρέφει το manifest."""
    manifest_path = backup_dir / MANIFEST
    if not manifest_path.is_file():
        raise BackupError(f"Χωρίς manifest: {backup_dir}")
    manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    for key in ("db", "files"):
        entry = manifest.get(key)
        if entry and _sha256(backup_dir / entry["file"]) != entry["sha256"]:
            raise BackupError(f"Αλλοιωμένο αρχείο στο αντίγραφο: {entry['file']}")
    return manifest


def restore_backup(settings: Settings, backup_dir: Path) -> None:
    """Επαναφορά βάσης (και αρχείων) από αντίγραφο. **Η υπηρεσία πρέπει να είναι σταματημένη.**

    Η τρέχουσα βάση κρατιέται δίπλα ως `<db>.before-restore`.
    """
    manifest = verify_backup(backup_dir)
    db_path = settings.paths.db
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        # Με το backup API (όχι αντιγραφή αρχείου): περιλαμβάνει ό,τι είναι ακόμη στο -wal.
        before = db_path.with_name(db_path.name + ".before-restore")
        before.unlink(missing_ok=True)
        with _db(db_path) as src, _db(before) as dst:
            src.backup(dst)
    for suffix in ("-wal", "-shm"):
        db_path.with_name(db_path.name + suffix).unlink(missing_ok=True)
    tmp = db_path.with_name(db_path.name + ".restoring")
    shutil.copy2(backup_dir / manifest["db"]["file"], tmp)
    tmp.replace(db_path)
    if manifest.get("files"):
        files_dir = settings.paths.files
        if files_dir.exists():
            shutil.rmtree(files_dir)
        files_dir.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(backup_dir / manifest["files"]["file"], "r:gz") as tar:
            _safe_extract(tar, files_dir.parent)
        extracted = files_dir.parent / "files"
        if extracted != files_dir:
            extracted.rename(files_dir)


def _safe_extract(tar: tarfile.TarFile, dest: Path) -> None:
    """Εξαγωγή χωρίς διαδρομές έξω από τον προορισμό/συνδέσμους (και σε Python 3.11.2)."""
    if hasattr(tarfile, "data_filter"):
        tar.extractall(dest, filter="data")
        return
    root = dest.resolve()
    for member in tar.getmembers():
        target = (dest / member.name).resolve()
        if not (member.isfile() or member.isdir()) or not target.is_relative_to(root):
            raise BackupError(f"Μη ασφαλές μέλος στο αρχείο: {member.name}")
    tar.extractall(dest)  # noqa: S202 — ελέγχθηκαν όλα τα μέλη παραπάνω

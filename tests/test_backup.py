"""Τεστ αντιγράφων ασφαλείας και migrations για το deploy (M1-T10 · docs/08 §6, FR-SYS-03)."""

import importlib.util
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType

import pytest

from app.config import Settings
from app.services.backup import (
    KEEP_LABELED,
    BackupError,
    BackupInfo,
    _db,
    create_backup,
    list_backups,
    parse_name,
    prune_backups,
    restore_backup,
    schema_revision,
    select_to_keep,
    verify_backup,
)
from app.services.schema import alembic_config, upgrade_schema

REPO_ROOT = Path(__file__).resolve().parent.parent
T0 = datetime(2026, 12, 4, 2, 30, tzinfo=UTC)


def _head() -> str:
    from alembic.script import ScriptDirectory

    head = ScriptDirectory.from_config(alembic_config(Path("x.db"))).get_current_head()
    assert head
    return head


HEAD = _head()


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / "tools" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def live(settings: Settings) -> Settings:
    """Βάση με σχήμα, ένα δεδομένο και ένα αρχείο στο paths.files."""
    upgrade_schema(settings.paths.db)
    with _db(settings.paths.db) as conn:
        conn.execute("INSERT INTO setting(key, value_json) VALUES ('marker', '\"πρώτο\"')")
    settings.paths.files.mkdir(parents=True, exist_ok=True)
    (settings.paths.files / "φωτογραφία.txt").write_text("δεδομένα", encoding="utf-8")
    return settings


def _marker(db: Path) -> str:
    with _db(db) as conn:
        return str(conn.execute("SELECT value_json FROM setting WHERE key='marker'").fetchone()[0])


# ── Δημιουργία / έλεγχος ──


def test_create_backup(live: Settings) -> None:
    """docs/08 §6: online backup SQLite + files.tar.gz + manifest με sha256 και revision."""
    info = create_backup(live, now=T0)
    assert info.path.name == "2026-12-04_023000" and info.label is None
    manifest = json.loads((info.path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["schema_revision"] == schema_revision(live.paths.db) == HEAD
    assert manifest["files"]["file"] == "files.tar.gz"
    assert _marker(info.path / "mitroo.db") == '"πρώτο"'
    assert verify_backup(info.path)["app_version"]
    assert [b.path for b in list_backups(live.paths.backups)] == [info.path]
    assert not list(live.paths.backups.glob(".tmp-*"))


def test_backup_label_and_errors(live: Settings, settings: Settings) -> None:
    info = create_backup(live, label="pre-v0.2.0", now=T0)
    assert info.path.name == "2026-12-04_023000_pre-v0.2.0"
    assert parse_name(info.path.name) == (T0, "pre-v0.2.0")
    with pytest.raises(BackupError, match="ετικέτα"):
        create_backup(live, label="κακή ετικέτα", now=T0 + timedelta(seconds=1))
    with pytest.raises(BackupError, match="Υπάρχει ήδη"):
        create_backup(live, label="pre-v0.2.0", now=T0)


def test_backup_without_database(settings: Settings) -> None:
    with pytest.raises(BackupError, match="Δεν υπάρχει βάση"):
        create_backup(settings)


def test_backup_without_files_dir(live: Settings) -> None:
    import shutil

    shutil.rmtree(live.paths.files)
    info = create_backup(live, now=T0)
    assert verify_backup(info.path)["files"] is None


def test_verify_detects_corruption(live: Settings) -> None:
    info = create_backup(live, now=T0)
    with (info.path / "mitroo.db").open("ab") as fh:
        fh.write(b"x")
    with pytest.raises(BackupError, match="Αλλοιωμένο"):
        verify_backup(info.path)


def test_incomplete_backups_are_ignored(live: Settings) -> None:
    (live.paths.backups / "2026-12-01_010101").mkdir(parents=True)  # χωρίς manifest
    (live.paths.backups / "άσχετο").mkdir()
    assert list_backups(live.paths.backups) == []


# ── Διατήρηση ──


def _infos(*specs: tuple[datetime, str | None]) -> list[BackupInfo]:
    return [BackupInfo(Path(f"/b/{d:%Y%m%d%H%M%S}{lab or ''}"), d, lab) for d, lab in specs]


def test_keep_daily_and_weekly() -> None:
    """docs/08 §6: νεότερο ανά ημέρα για N ημέρες και νεότερο ανά εβδομάδα για M εβδομάδες."""
    days = [T0 - timedelta(days=n) for n in range(80)]
    extra_same_day = T0 - timedelta(hours=1)
    backups = _infos(*[(d, None) for d in days], (extra_same_day, None))
    keep = select_to_keep(backups, keep_daily=14, keep_weekly=8)
    kept = sorted((b for b in backups if b.path in keep), key=lambda b: b.created, reverse=True)
    daily = [b for b in kept if b.created >= T0 - timedelta(days=13)]
    assert len(daily) == 14 and extra_same_day not in [b.created for b in kept]
    weeks = {b.created.isocalendar()[:2] for b in kept}
    assert len(weeks) == 8
    assert all(b.created >= T0 - timedelta(days=13) or b.created.weekday() == 6 for b in kept)


def test_keep_labeled() -> None:
    labeled = _infos(*[(T0 - timedelta(days=n), f"pre-v0.{n}.0") for n in range(8)])
    keep = select_to_keep(labeled, keep_daily=14, keep_weekly=8)
    assert keep == {b.path for b in labeled[:KEEP_LABELED]}


def test_prune(live: Settings) -> None:
    """Ο καθαρισμός σβήνει όσα δεν κρατούνται και τα μισά (.tmp-*)."""
    for n in range(4):
        create_backup(live, now=T0 - timedelta(days=n))
    (live.paths.backups / ".tmp-μισό").mkdir()
    live = live.model_copy(
        update={"backup": live.backup.model_copy(update={"keep_daily": 2, "keep_weekly": 0})}
    )
    removed = prune_backups(live)
    assert len(removed) == 2
    assert [b.created for b in list_backups(live.paths.backups)] == [T0, T0 - timedelta(days=1)]
    assert not (live.paths.backups / ".tmp-μισό").exists()


# ── Επαναφορά ──


def test_restore_backup(live: Settings) -> None:
    """Επαναφορά βάσης και αρχείων· η τρέχουσα βάση κρατιέται ως .before-restore."""
    info = create_backup(live, now=T0)
    with _db(live.paths.db) as conn:
        conn.execute("UPDATE setting SET value_json='\"δεύτερο\"' WHERE key='marker'")
    (live.paths.files / "φωτογραφία.txt").unlink()
    (live.paths.files / "νέο.txt").write_text("x", encoding="utf-8")

    restore_backup(live, info.path)
    assert _marker(live.paths.db) == '"πρώτο"'
    before = live.paths.db.with_name(live.paths.db.name + ".before-restore")
    assert _marker(before) == '"δεύτερο"'
    assert sorted(p.name for p in live.paths.files.iterdir()) == ["φωτογραφία.txt"]


# ── Εργαλεία γραμμής εντολών ──


def test_cli_backup(live: Settings, capsys: pytest.CaptureFixture[str]) -> None:
    cli = _load("backup")
    cfg = str(live.config_file)
    assert cli.main(["--config", cfg, "create", "--label", "manual", "--prune"]) == 0
    created = list_backups(live.paths.backups)[0]
    assert cli.main(["--config", cfg, "list"]) == 0
    assert created.name in capsys.readouterr().out
    assert cli.main(["--config", cfg, "verify", str(created.path)]) == 0
    assert cli.main(["--config", cfg, "restore", str(created.path)]) == 2  # χωρίς --yes
    assert cli.main(["--config", cfg, "restore", str(created.path), "--yes"]) == 0
    assert cli.main(["--config", cfg, "create", "--label", "κακό"]) == 1


def test_cli_migrate(settings: Settings, capsys: pytest.CaptureFixture[str]) -> None:
    """FR-SYS-03: το deploy εφαρμόζει migrations με tools/migrate.py (ιδεμποτικά)."""
    cli = _load("migrate")
    cfg = str(settings.config_file)
    assert cli.main(["--config", cfg]) == 0
    assert f"(κενή) → {HEAD}" in capsys.readouterr().out
    assert cli.main(["--config", cfg]) == 0
    assert f"{HEAD} → {HEAD}" in capsys.readouterr().out
    assert schema_revision(settings.paths.db) == HEAD

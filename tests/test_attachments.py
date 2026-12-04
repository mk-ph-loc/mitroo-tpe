"""Τεστ συνημμένων/φωτογραφιών και ασφαλούς upload (M2-T05 · FR-AST-10, NFR-06)."""

import re
import stat
import struct
import zlib
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import Asset, Attachment, AuditLog, Event
from app.domain.enums import AttachmentKind
from app.domain.uploads import (
    JPEG,
    PDF,
    PNG,
    UploadError,
    display_name,
    sniff,
    strip_jpeg_metadata,
    strip_png_metadata,
)
from app.services.attachments import delete_attachment, discard_file, file_path, save_attachment
from app.services.backup import create_backup
from app.services.seed import seed_inventory
from tests.web_helpers import SAMPLE

CODE = "ΚΤ-900002"
URL = "/assets/" + quote(CODE)
SECRET = b"GPS-37.9N-23.7E"


def make_jpeg(orientation: int | None = 6, with_gps: bool = True) -> bytes:
    """Συνθετικό JPEG: APP0, APP1 (EXIF με προσανατολισμό + «GPS»), σχόλιο, DQT, SOS, δεδομένα."""
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    entries = []
    if orientation:
        entries.append(struct.pack(">HHIHH", 0x0112, 3, 1, orientation, 0))
    if with_gps:
        entries.append(struct.pack(">HHII", 0x8825, 4, 1, 26 + 12 * len(entries)))
    tiff = b"MM\x00*" + struct.pack(">I", 8) + struct.pack(">H", len(entries)) + b"".join(entries)
    tiff += struct.pack(">I", 0) + SECRET
    payload = b"Exif\x00\x00" + tiff
    app1 = b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload
    comment = b"\xff\xfe" + struct.pack(">H", 2 + 14) + b"secret comment"
    dqt = b"\xff\xdb" + struct.pack(">H", 67) + bytes(65)
    sos = b"\xff\xda" + struct.pack(">H", 8) + bytes(6) + b"IMAGEDATA" + b"\xff\xd9"
    return b"\xff\xd8" + app0 + app1 + comment + dqt + sos


def _chunk(ctype: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", zlib.crc32(ctype + data))


def make_png(with_text: bool = True) -> bytes:
    ihdr = _chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    text = (
        _chunk(b"tEXt", b"Comment\x00" + SECRET) + _chunk(b"eXIf", b"MM\x00*" + SECRET)
        if with_text
        else b""
    )
    idat = _chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
    return b"\x89PNG\r\n\x1a\n" + ihdr + text + idat + _chunk(b"IEND", b"")


PDF_BYTES = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


# ── Domain ──


def test_sniff_by_content_not_name() -> None:
    """NFR-06: ο τύπος από τα bytes — ένα .exe με όνομα .jpg απορρίπτεται."""
    assert sniff(make_jpeg()) is JPEG and sniff(make_png()) is PNG and sniff(PDF_BYTES) is PDF
    assert JPEG.kind is AttachmentKind.PHOTO and PDF.kind is AttachmentKind.DOCUMENT
    for bad in (b"MZ\x90\x00binary", b"<svg onload=alert(1)>", b"<html>", b"GIF89a"):
        with pytest.raises(UploadError, match="JPEG, PNG ή PDF"):
            sniff(bad)


def test_jpeg_metadata_removed_orientation_kept() -> None:
    """Φωτογραφία κινητού: φεύγουν EXIF/GPS/σχόλια, μένει ο προσανατολισμός και η εικόνα."""
    original = make_jpeg(orientation=6)
    cleaned = strip_jpeg_metadata(original)
    assert SECRET not in cleaned and b"secret comment" not in cleaned
    assert b"JFIF" in cleaned and cleaned.endswith(b"IMAGEDATA\xff\xd9")
    assert b"Exif\x00\x00II*\x00" in cleaned  # ελάχιστο EXIF
    from app.domain.uploads import _jpeg_orientation

    app1 = cleaned[cleaned.index(b"Exif") :]
    assert _jpeg_orientation(app1) == 6
    upright = strip_jpeg_metadata(make_jpeg(orientation=1))
    assert b"Exif" not in upright and SECRET not in upright
    assert b"Exif" not in strip_jpeg_metadata(make_jpeg(orientation=None, with_gps=False))


def test_png_metadata_removed() -> None:
    cleaned = strip_png_metadata(make_png())
    assert SECRET not in cleaned and b"IHDR" in cleaned and b"IDAT" in cleaned
    assert cleaned.endswith(_chunk(b"IEND", b""))


@pytest.mark.parametrize("data", [b"\xff\xd8\xff\xe1\x00\x40short", b"\xff\xd8\xff\xdb\x00\x02"])
def test_corrupted_jpeg(data: bytes) -> None:
    with pytest.raises(UploadError, match="Κατεστραμμένο"):
        strip_jpeg_metadata(data)


def test_corrupted_png() -> None:
    with pytest.raises(UploadError, match="Κατεστραμμένο"):
        strip_png_metadata(make_png()[:-12])


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("../../etc/passwd.jpg", "passwd.jpg"),
        ("C:\\Users\\x\\Φωτό ετικέτας.JPEG", "Φωτό ετικέτας.jpg"),
        ("τιμολόγιο.pdf.exe", "τιμολόγιο.pdf.pdf"),
        ('κακό<>:"|?*.png', "κακό_.jpg"),
        ("", "αρχείο.jpg"),
        ("...", "αρχείο.jpg"),
    ],
)
def test_display_name(raw: str, expected: str) -> None:
    """Το όνομα χωρίς φάκελο/επικίνδυνους χαρακτήρες, με επέκταση από τον πραγματικό τύπο."""
    file_type = PDF if expected.endswith(".pdf") else JPEG
    assert display_name(raw, file_type) == expected


# ── Service ──


@pytest.fixture
def ctx(session: Session, settings: Settings) -> tuple[Session, Settings, Asset]:
    with session.begin():
        seed_inventory(session, SAMPLE)
    asset = session.scalar(select(Asset).where(Asset.kt_code == CODE))
    assert asset is not None
    return session, settings, asset


def test_save_attachment(ctx: tuple[Session, Settings, Asset]) -> None:
    """FR-AST-10: αρχείο με τυχαίο όνομα, 0640, sha256, event και audit."""
    session, settings, asset = ctx
    att = save_attachment(session, settings, asset, "Φωτό.jpg", make_jpeg(), "πίσω όψη")
    session.commit()
    path = file_path(settings, att)
    assert path.is_file() and path.parent.parent == settings.paths.files / "attachments"
    assert re.fullmatch(r"[0-9a-f]{32}\.jpg", att.stored_name) and att.original_name == "Φωτό.jpg"
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    assert SECRET not in path.read_bytes() and att.size_bytes == path.stat().st_size
    assert att.kind == "photo" and att.caption == "πίσω όψη" and att.content_type == "image/jpeg"
    event = session.scalars(
        select(Event).where(Event.asset_id == asset.id).order_by(Event.id.desc())
    ).first()
    assert event is not None and event.data_json["attachment"]["action"] == "add"
    audit = session.scalars(select(AuditLog).where(AuditLog.entity == "attachment")).one()
    assert audit.after_json["sha256"] == att.sha256


def test_save_rejections(ctx: tuple[Session, Settings, Asset]) -> None:
    session, settings, asset = ctx
    save_attachment(session, settings, asset, "a.pdf", PDF_BYTES)
    with pytest.raises(UploadError, match="υπάρχει ήδη"):
        save_attachment(session, settings, asset, "άλλο.pdf", PDF_BYTES)
    with pytest.raises(UploadError, match="κενό"):
        save_attachment(session, settings, asset, "x.pdf", b"")
    small = settings.model_copy(
        update={"uploads": settings.uploads.model_copy(update={"max_mb": 1})}
    )
    with pytest.raises(UploadError, match="1 MB"):
        save_attachment(session, small, asset, "big.pdf", PDF_BYTES + bytes(1024 * 1024))
    with pytest.raises(UploadError, match="JPEG, PNG ή PDF"):
        save_attachment(session, settings, asset, "x.jpg", b"MZ")


def test_delete_attachment(ctx: tuple[Session, Settings, Asset]) -> None:
    session, settings, asset = ctx
    att = save_attachment(session, settings, asset, "a.png", make_png())
    session.commit()
    path = delete_attachment(session, settings, asset, att.id)
    session.commit()
    discard_file(path)
    assert not path.exists() and session.get(Attachment, att.id) is None
    with pytest.raises(UploadError, match="δεν βρέθηκε"):
        delete_attachment(session, settings, asset, att.id)


def test_attachments_are_backed_up(ctx: tuple[Session, Settings, Asset], db_path: Path) -> None:
    """docs/08 §6: τα συνημμένα μπαίνουν στο files.tar.gz του αντιγράφου."""
    import tarfile

    session, settings, asset = ctx
    att = save_attachment(session, settings, asset, "a.pdf", PDF_BYTES)
    session.commit()
    paths = settings.paths.model_copy(update={"db": db_path})
    info = create_backup(settings.model_copy(update={"paths": paths}))
    with tarfile.open(info.path / "files.tar.gz") as tar:
        names = tar.getnames()
    assert f"files/attachments/{att.stored_name[:2]}/{att.stored_name}" in names


# ── Web ──


def _csrf(html: str) -> str:
    m = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert m
    return m.group(1)


def test_upload_view_download_delete(web: TestClient) -> None:
    """Ανέβασμα 2 αρχείων → εμφάνιση στην καρτέλα → προβολή/λήψη → διαγραφή."""
    html = web.get(URL).text
    assert 'enctype="multipart/form-data"' in html
    files = [
        ("files", ("ετικέτα.jpg", make_jpeg(), "image/jpeg")),
        ("files", ("τιμολόγιο.pdf", PDF_BYTES, "application/pdf")),
    ]
    resp = web.post(
        URL + "/attachments",
        data={"csrf_token": _csrf(html), "caption": "παραλαβή"},
        files=files,
        follow_redirects=False,
    )
    assert resp.status_code == 303 and resp.headers["location"] == URL + "#synimmena"
    card = web.get(URL).text
    assert "Ανέβηκαν 2 αρχεία." in card and "Προσθήκη φωτογραφίας: ετικέτα.jpg" in card
    ids = re.findall(r'href="/attachments/(\d+)"', card)
    assert len(set(ids)) == 2
    photo = web.get(f"/attachments/{ids[0]}")
    assert photo.status_code == 200 and photo.headers["content-type"] == "image/jpeg"
    assert photo.headers["x-content-type-options"] == "nosniff"
    assert photo.headers["content-disposition"].startswith("inline")
    assert SECRET not in photo.content
    pdf_id = re.search(r'href="/attachments/(\d+)\?download=1"', card)
    assert pdf_id
    dl = web.get(f"/attachments/{pdf_id.group(1)}?download=1")
    assert dl.headers["content-disposition"].startswith("attachment")
    assert "filename*=utf-8''" in dl.headers["content-disposition"].lower()
    token = _csrf(card)
    web.post(
        f"{URL}/attachments/{pdf_id.group(1)}/delete",
        data={"csrf_token": token},
        follow_redirects=False,
    )
    assert web.get(f"/attachments/{pdf_id.group(1)}").status_code == 404
    assert "Διαγραφή εγγράφου: τιμολόγιο.pdf" in web.get(URL).text


def test_upload_errors(web: TestClient) -> None:
    token = _csrf(web.get(URL).text)
    resp = web.post(
        URL + "/attachments",
        data={"csrf_token": token},
        files=[("files", ("ιός.jpg", b"MZ\x90binary", "image/jpeg"))],
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert "ιός.jpg: Επιτρέπονται μόνο αρχεία JPEG, PNG ή PDF." in web.get(URL).text
    web.post(URL + "/attachments", data={"csrf_token": token}, follow_redirects=False)
    assert "Επιλέξτε τουλάχιστον ένα αρχείο." in web.get(URL).text


def test_upload_requires_csrf_and_login(
    web: TestClient, seeded_settings: Settings, clock: object
) -> None:
    files = [("files", ("a.pdf", PDF_BYTES, "application/pdf"))]
    assert web.post(URL + "/attachments", files=files).status_code == 403
    from app.main import create_app

    with TestClient(create_app(seeded_settings)) as anon:
        assert anon.get("/attachments/1", follow_redirects=False).status_code == 303


def test_upgrade_seeded_db_from_0001(tmp_path: Path) -> None:
    """docs/08 §3: η migration 0002 εφαρμόζεται σε βάση της 0.1.0 με δεδομένα χωρίς απώλειες."""
    from sqlalchemy import func

    from app.db.session import make_engine, make_session_factory
    from app.services.backup import schema_revision
    from app.services.schema import upgrade_schema

    db = tmp_path / "old.db"
    upgrade_schema(db, "0001")
    engine = make_engine(db)
    with make_session_factory(engine)() as s, s.begin():
        s.execute(
            Asset.__table__.insert().values(
                kt_code="ΚΤ-900001", description="Παλιό", quantity=1, status="unknown"
            )
        )
    engine.dispose()
    upgrade_schema(db)
    assert schema_revision(db) >= "0002"
    engine = make_engine(db)
    with make_session_factory(engine)() as s:
        assert s.scalar(select(func.count()).select_from(Asset)) == 1
        assert s.scalar(select(func.count()).select_from(Attachment)) == 0
    engine.dispose()

"""Ασφαλή uploads (M2-T05, NFR-06): τύπος από το περιεχόμενο, καθαρισμός μεταδεδομένων, ονόματα.

- Ο τύπος αναγνωρίζεται από τα πρώτα bytes (magic), **όχι** από την επέκταση ή το
  Content-Type του browser. Επιτρέπονται JPEG, PNG (φωτογραφίες) και PDF (έγγραφα).
- JPEG: αφαιρούνται EXIF/XMP/IPTC/σχόλια (π.χ. GPS από κινητό)· κρατιέται μόνο ο
  **προσανατολισμός** (ώστε η φωτογραφία να μη φαίνεται γυρισμένη) σε ελάχιστο EXIF.
- PNG: αφαιρούνται τα chunks eXIf/tEXt/zTXt/iTXt/tIME.
"""

from __future__ import annotations

import re
import struct
import unicodedata
from dataclasses import dataclass

from app.domain.enums import AttachmentKind


class UploadError(ValueError):
    """Μη αποδεκτό αρχείο (το μήνυμα εμφανίζεται στον χρήστη)."""


@dataclass(frozen=True)
class FileType:
    content_type: str
    extension: str
    kind: AttachmentKind


JPEG = FileType("image/jpeg", ".jpg", AttachmentKind.PHOTO)
PNG = FileType("image/png", ".png", AttachmentKind.PHOTO)
PDF = FileType("application/pdf", ".pdf", AttachmentKind.DOCUMENT)
ALLOWED_DESCRIPTION = "JPEG, PNG ή PDF"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def sniff(data: bytes) -> FileType:
    """Τύπος αρχείου από το περιεχόμενο· αλλιώς `UploadError`."""
    if data.startswith(b"\xff\xd8\xff"):
        return JPEG
    if data.startswith(PNG_SIGNATURE):
        return PNG
    if data[:1024].lstrip().startswith(b"%PDF-"):
        return PDF
    raise UploadError(f"Επιτρέπονται μόνο αρχεία {ALLOWED_DESCRIPTION}.")


# ── JPEG ──

_KEEP_JPEG_APP = {0xE0, 0xE2, 0xEE}  # JFIF, ICC προφίλ χρωμάτων, Adobe
_STANDALONE = {0x01, *range(0xD0, 0xD8)}


def _jpeg_orientation(app1: bytes) -> int | None:
    """Τιμή Orientation (0x0112) από segment EXIF, αν υπάρχει."""
    if not app1.startswith(b"Exif\x00\x00") or len(app1) < 14:
        return None
    tiff = app1[6:]
    endian = {b"II": "<", b"MM": ">"}.get(tiff[:2])
    if endian is None:
        return None
    try:
        (ifd,) = struct.unpack(endian + "I", tiff[4:8])
        (count,) = struct.unpack(endian + "H", tiff[ifd : ifd + 2])
        for i in range(count):
            entry = tiff[ifd + 2 + 12 * i : ifd + 14 + 12 * i]
            tag, typ, _n = struct.unpack(endian + "HHI", entry[:8])
            if tag == 0x0112 and typ == 3:
                (value,) = struct.unpack(endian + "H", entry[8:10])
                return value if 1 <= value <= 8 else None
    except struct.error:
        return None
    return None


def _minimal_exif(orientation: int) -> bytes:
    """APP1 με μόνο το Orientation (little-endian TIFF, ένα IFD με μία εγγραφή)."""
    tiff = b"II*\x00" + struct.pack("<I", 8) + struct.pack("<H", 1)
    tiff += struct.pack("<HHIHH", 0x0112, 3, 1, orientation, 0) + struct.pack("<I", 0)
    payload = b"Exif\x00\x00" + tiff
    return b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload


def strip_jpeg_metadata(data: bytes) -> bytes:
    """Αφαιρεί APP1 (EXIF/XMP), APP13 (IPTC), σχόλια κ.λπ. από JPEG· κρατά τον προσανατολισμό."""
    if not data.startswith(b"\xff\xd8"):
        raise UploadError("Κατεστραμμένο JPEG.")
    out = bytearray(b"\xff\xd8")
    pos, orientation, inserted = 2, None, False
    while pos < len(data):
        if data[pos] != 0xFF:
            raise UploadError("Κατεστραμμένο JPEG.")
        marker = data[pos + 1] if pos + 1 < len(data) else None
        if marker is None:
            raise UploadError("Κατεστραμμένο JPEG.")
        if marker == 0xFF:  # γέμισμα
            pos += 1
            continue
        if marker in _STANDALONE:
            out += data[pos : pos + 2]
            pos += 2
            continue
        if pos + 4 > len(data):
            raise UploadError("Κατεστραμμένο JPEG.")
        (length,) = struct.unpack(">H", data[pos + 2 : pos + 4])
        end = pos + 2 + length
        if length < 2 or end > len(data):
            raise UploadError("Κατεστραμμένο JPEG.")
        segment = data[pos:end]
        if marker == 0xE1 and orientation is None:
            orientation = _jpeg_orientation(segment[4:])
        keep = marker in _KEEP_JPEG_APP or not (0xE0 <= marker <= 0xEF or marker == 0xFE)
        if marker == 0xDA:  # Start of Scan: από εδώ και πέρα τα δεδομένα εικόνας αυτούσια
            if orientation and orientation != 1 and not inserted:
                out += _minimal_exif(orientation)
            out += data[pos:]
            return bytes(out)
        if keep:
            if marker != 0xE0 and not inserted and orientation and orientation != 1:
                out += _minimal_exif(orientation)
                inserted = True
            out += segment
        pos = end
    raise UploadError("Κατεστραμμένο JPEG (χωρίς δεδομένα εικόνας).")


# ── PNG ──

_DROP_PNG_CHUNKS = {b"eXIf", b"tEXt", b"zTXt", b"iTXt", b"tIME"}


def strip_png_metadata(data: bytes) -> bytes:
    if not data.startswith(PNG_SIGNATURE):
        raise UploadError("Κατεστραμμένο PNG.")
    out = bytearray(PNG_SIGNATURE)
    pos = len(PNG_SIGNATURE)
    while pos + 8 <= len(data):
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        ctype = data[pos + 4 : pos + 8]
        end = pos + 12 + length
        if end > len(data):
            raise UploadError("Κατεστραμμένο PNG.")
        if ctype not in _DROP_PNG_CHUNKS:
            out += data[pos:end]
        pos = end
        if ctype == b"IEND":
            return bytes(out)
    raise UploadError("Κατεστραμμένο PNG (χωρίς IEND).")


def clean_file(data: bytes, file_type: FileType) -> bytes:
    """Περιεχόμενο προς αποθήκευση (χωρίς μεταδεδομένα για εικόνες, αυτούσιο για PDF)."""
    if file_type is JPEG:
        return strip_jpeg_metadata(data)
    if file_type is PNG:
        return strip_png_metadata(data)
    return data


# ── Ονόματα ──

_UNSAFE_NAME = re.compile(r"[\x00-\x1f\x7f/\\:*?\"<>|]+")


def display_name(raw: str | None, file_type: FileType, max_len: int = 200) -> str:
    """Όνομα για εμφάνιση/λήψη: χωρίς φάκελο και επικίνδυνους χαρακτήρες, με σωστή επέκταση."""
    name = unicodedata.normalize("NFC", raw or "")
    name = re.split(r"[/\\]", name)[-1]
    name = _UNSAFE_NAME.sub("_", name).strip(" .")
    stem = name.rsplit(".", 1)[0] if "." in name else name
    stem = stem[: max_len - len(file_type.extension)] or "αρχείο"
    return stem + file_type.extension

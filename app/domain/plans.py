"""Σχεδιαγράμματα χώρων (M5-T02, FR-LOC-02, ADR-0014): τύπος, καθαρισμός SVG, διαστάσεις.

Δεκτοί τύποι: **PNG, JPEG** (με τον καθαρισμό μεταδεδομένων του ADR-0013) και **SVG**.
Το SVG ξαναχτίζεται από λευκή λίστα στοιχείων/ιδιοτήτων:
- απορρίπτεται DOCTYPE με εσωτερικό υποσύνολο ή `<!ENTITY>` (XXE, «billion laughs»)·
- αφαιρούνται `<script>`, `<foreignObject>`, `<image>`, `<a>`, `<metadata>`, κάθε `on*`,
  στοιχεία/ιδιότητες άλλων namespaces (Inkscape, sodipodi, Illustrator)·
- `href`/`xlink:href` μόνο τοπικά (`#id`)· `url(...)` μόνο τοπικά· CSS χωρίς `@import`,
  `expression`, `javascript:` ή διαφυγές (`\\`)·
- χωρίς `viewBox` προστίθεται από τα `width`/`height`· οι διαστάσεις κρατιούνται για την
  αναλογία πλευρών (M5-T03: οι θέσεις αποθηκεύονται σε σχετικές συντεταγμένες 0–1).
"""

from __future__ import annotations

import re
import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from app.domain.uploads import JPEG, PNG, UploadError, clean_file

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
XML_NS = "http://www.w3.org/XML/1998/namespace"
ALLOWED_DESCRIPTION = "PNG, JPEG ή SVG"


@dataclass(frozen=True)
class PreparedPlan:
    """Καθαρισμένο σχεδιάγραμμα έτοιμο για αποθήκευση."""

    content: bytes
    content_type: str
    extension: str
    width: float
    height: float

    @property
    def is_svg(self) -> bool:
        return self.content_type == SVG_CONTENT_TYPE


SVG_CONTENT_TYPE = "image/svg+xml"

# ── Διαστάσεις εικόνων ──

_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def png_size(data: bytes) -> tuple[int, int]:
    """Πλάτος/ύψος από το IHDR."""
    if len(data) < 24 or data[12:16] != b"IHDR":
        raise UploadError("Κατεστραμμένο PNG.")
    width, height = struct.unpack(">II", data[16:24])
    if not width or not height:
        raise UploadError("Κατεστραμμένο PNG.")
    return width, height


def jpeg_size(data: bytes) -> tuple[int, int]:
    """Πλάτος/ύψος από το πρώτο segment SOFn."""
    pos = 2
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            break
        marker = data[pos + 1]
        if marker == 0xFF:
            pos += 1
            continue
        if marker in {0x01, *range(0xD0, 0xD8)}:
            pos += 2
            continue
        (length,) = struct.unpack(">H", data[pos + 2 : pos + 4])
        if marker in _SOF and pos + 9 <= len(data):
            height, width = struct.unpack(">HH", data[pos + 5 : pos + 9])
            if width and height:
                return width, height
            break
        if marker == 0xDA:
            break
        pos += 2 + length
    raise UploadError("Δεν βρέθηκαν οι διαστάσεις του JPEG.")


# ── SVG ──

ALLOWED_ELEMENTS = frozenset(
    [
        "svg",
        "g",
        "defs",
        "title",
        "desc",
        "symbol",
        "use",
        "rect",
        "circle",
        "ellipse",
        "line",
        "polyline",
        "polygon",
        "path",
        "text",
        "tspan",
        "textPath",
        "linearGradient",
        "radialGradient",
        "stop",
        "pattern",
        "clipPath",
        "mask",
        "marker",
        "style",
    ]
)

ALLOWED_ATTRIBUTES = frozenset(
    [
        "id",
        "class",
        "style",
        "transform",
        "viewBox",
        "width",
        "height",
        "x",
        "y",
        "x1",
        "y1",
        "x2",
        "y2",
        "cx",
        "cy",
        "r",
        "rx",
        "ry",
        "fx",
        "fy",
        "d",
        "points",
        "pathLength",
        "fill",
        "fill-opacity",
        "fill-rule",
        "stroke",
        "stroke-width",
        "stroke-opacity",
        "stroke-dasharray",
        "stroke-dashoffset",
        "stroke-linecap",
        "stroke-linejoin",
        "stroke-miterlimit",
        "opacity",
        "color",
        "display",
        "visibility",
        "vector-effect",
        "paint-order",
        "font-family",
        "font-size",
        "font-weight",
        "font-style",
        "font-variant",
        "text-anchor",
        "dominant-baseline",
        "alignment-baseline",
        "baseline-shift",
        "letter-spacing",
        "word-spacing",
        "text-decoration",
        "dx",
        "dy",
        "rotate",
        "textLength",
        "lengthAdjust",
        "startOffset",
        "preserveAspectRatio",
        "gradientUnits",
        "gradientTransform",
        "spreadMethod",
        "offset",
        "stop-color",
        "stop-opacity",
        "patternUnits",
        "patternContentUnits",
        "patternTransform",
        "clipPathUnits",
        "clip-path",
        "clip-rule",
        "mask",
        "maskUnits",
        "maskContentUnits",
        "marker-start",
        "marker-mid",
        "marker-end",
        "markerWidth",
        "markerHeight",
        "markerUnits",
        "refX",
        "refY",
        "orient",
        "version",
    ]
)
HREF_ELEMENTS = frozenset({"use", "textPath", "linearGradient", "radialGradient", "pattern"})

_DOCTYPE_SIMPLE = re.compile(rb"<!DOCTYPE\s[^\[>]*>", re.IGNORECASE)
_URL = re.compile(r"url\(\s*(['\"]?)\s*([^)'\"]*)", re.IGNORECASE)
_BAD_CSS = re.compile(r"@import|expression\s*\(|javascript:|behavior\s*:|-moz-binding|\\", re.I)
_LENGTH = re.compile(r"^\s*([0-9]*\.?[0-9]+)\s*(px)?\s*$")


def looks_like_svg(data: bytes) -> bool:
    head = data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n")
    return head.startswith(b"<") and b"<svg" in head


def safe_css(text: str) -> bool:
    """CSS χωρίς εξωτερικούς πόρους ή κώδικα (μόνο `url(#…)`)."""
    if _BAD_CSS.search(text):
        return False
    return all(m.group(2).strip().startswith("#") for m in _URL.finditer(text))


def _local(tag: str) -> tuple[str | None, str]:
    if tag.startswith("{"):
        ns, _, name = tag[1:].partition("}")
        return ns, name
    return None, tag


def _clean_attributes(src: ET.Element, dst: ET.Element, name: str) -> None:
    for key, value in src.attrib.items():
        ns, attr = _local(key)
        if attr == "href" and ns in (None, XLINK_NS):
            if name in HREF_ELEMENTS and value.strip().startswith("#"):
                dst.set(f"{{{XLINK_NS}}}href" if ns else "href", value.strip())
            continue
        if ns == XML_NS and attr == "space":
            dst.set(key, value)
            continue
        if ns is not None or attr not in ALLOWED_ATTRIBUTES:
            continue
        if ("url(" in value.lower() or attr == "style") and not safe_css(value):
            continue
        dst.set(attr, value)


def _clean_element(src: ET.Element) -> ET.Element | None:
    ns, name = _local(src.tag)
    if ns != SVG_NS or name not in ALLOWED_ELEMENTS:
        return None
    if name == "style" and not safe_css(src.text or ""):
        return None
    dst = ET.Element(f"{{{SVG_NS}}}{name}")
    _clean_attributes(src, dst, name)
    dst.text = src.text
    previous: ET.Element | None = None
    for child in src:
        cleaned = _clean_element(child)
        if cleaned is None:
            # Το κείμενο μετά από αφαιρεμένο στοιχείο προσκολλάται στο προηγούμενο.
            if child.tail:
                if previous is not None:
                    previous.tail = (previous.tail or "") + child.tail
                else:
                    dst.text = (dst.text or "") + child.tail
            continue
        cleaned.tail = child.tail
        dst.append(cleaned)
        previous = cleaned
    return dst


def _number(value: str | None) -> float | None:
    m = _LENGTH.match(value or "")
    return float(m.group(1)) if m else None


def _dimensions(root: ET.Element) -> tuple[float, float]:
    """Διαστάσεις από το viewBox (ή width/height, οπότε προστίθεται viewBox)."""
    view_box = root.get("viewBox")
    if view_box:
        parts = re.split(r"[\s,]+", view_box.strip())
        try:
            _x, _y, w, h = (float(p) for p in parts)
        except ValueError:
            raise UploadError("Άκυρο viewBox στο SVG.") from None
        if w > 0 and h > 0:
            return w, h
        raise UploadError("Άκυρο viewBox στο SVG.")
    width, height = _number(root.get("width")), _number(root.get("height"))
    if width and height:
        root.set("viewBox", f"0 0 {width:g} {height:g}")
        return width, height
    raise UploadError("Το SVG χρειάζεται viewBox ή width/height σε pixel.")


def sanitize_svg(data: bytes) -> tuple[bytes, float, float]:
    """Καθαρό SVG (bytes UTF-8), πλάτος και ύψος σε μονάδες του viewBox."""
    if re.search(rb"<!ENTITY", data, re.IGNORECASE):
        raise UploadError("Το SVG περιέχει ορισμούς ENTITY — δεν επιτρέπεται.")
    data = _DOCTYPE_SIMPLE.sub(b"", data.lstrip(b"\xef\xbb\xbf \t\r\n"))
    if re.search(rb"<!DOCTYPE", data, re.IGNORECASE):
        raise UploadError("Το SVG περιέχει DOCTYPE με εσωτερικούς ορισμούς — δεν επιτρέπεται.")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise UploadError(f"Άκυρο SVG ({exc}).") from None
    if _local(root.tag) != (SVG_NS, "svg"):
        raise UploadError("Το αρχείο δεν είναι SVG (λείπει το <svg> με το σωστό namespace).")
    clean = _clean_element(root)
    assert clean is not None
    width, height = _dimensions(clean)
    ET.register_namespace("", SVG_NS)
    ET.register_namespace("xlink", XLINK_NS)
    content = ET.tostring(clean, encoding="utf-8", xml_declaration=True)
    return content, width, height


# ── Κοινή είσοδος ──


def prepare_plan(data: bytes) -> PreparedPlan:
    """Αναγνωρίζει τον τύπο από το περιεχόμενο και επιστρέφει καθαρό αρχείο με διαστάσεις."""
    if not data:
        raise UploadError("Το αρχείο είναι κενό.")
    if data.startswith(b"\xff\xd8\xff"):
        content = clean_file(data, JPEG)
        jw, jh = jpeg_size(content)
        return PreparedPlan(content, JPEG.content_type, JPEG.extension, jw, jh)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        content = clean_file(data, PNG)
        pw, ph = png_size(content)
        return PreparedPlan(content, PNG.content_type, PNG.extension, pw, ph)
    if looks_like_svg(data):
        svg, svg_w, svg_h = sanitize_svg(data)
        return PreparedPlan(svg, SVG_CONTENT_TYPE, ".svg", svg_w, svg_h)
    raise UploadError(f"Επιτρέπονται μόνο σχεδιαγράμματα {ALLOWED_DESCRIPTION}.")


# ── Θέσεις πάνω στο σχεδιάγραμμα (M5-T03, FR-LOC-03) ──

ASPECT_TOLERANCE = 0.02
COORD_DECIMALS = 4


def parse_coord(text: str | None) -> float | None:
    """Σχετική συντεταγμένη 0–1 (δέχεται και κόμμα ως υποδιαστολή)· κενό → None."""
    value = (text or "").strip().replace(",", ".")
    if not value:
        return None
    try:
        number = float(value)
    except ValueError:
        raise ValueError("Η συντεταγμένη πρέπει να είναι αριθμός από 0 έως 1.") from None
    if not 0.0 <= number <= 1.0:  # απορρίπτει και nan/inf
        raise ValueError("Η συντεταγμένη πρέπει να είναι από 0 έως 1.")
    return round(number, COORD_DECIMALS)


def format_coord(value: float | None) -> str:
    return "" if value is None else f"{value:.{COORD_DECIMALS}f}".rstrip("0").rstrip(".")


def aspect_changed(
    old: tuple[float, float], new: tuple[float, float], tolerance: float = ASPECT_TOLERANCE
) -> bool:
    """Άλλαξε η αναλογία πλευρών (> `tolerance` σχετικά); Τότε οι θέσεις 0–1 «μετακινούνται»."""
    (ow, oh), (nw, nh) = old, new
    if min(ow, oh, nw, nh) <= 0:
        return False
    a, b = ow / oh, nw / nh
    return abs(a - b) / a > tolerance

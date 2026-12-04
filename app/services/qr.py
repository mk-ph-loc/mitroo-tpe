"""QR για δελτία και ετικέτες (FR-REP-04, FR-AST-11): SVG χωρίς Pillow, χωρίς inline στυλ (CSP).

Ο QR οδηγεί στο `<app.base_url>/qr/<κωδικός>` — σταθερό URL, ανεξάρτητο από τη δομή των
σελίδων της εφαρμογής (το `/qr/` μπορεί να είναι δημόσιο στο LAN, `app.public_qr`).
"""

from __future__ import annotations

from urllib.parse import quote

import qrcode
import qrcode.constants
from markupsafe import Markup

from app.config import Settings


def qr_url(settings: Settings, code: str) -> str:
    return settings.app.base_url.rstrip("/") + "/qr/" + quote(code, safe="")


def qr_svg(text: str, size_mm: float = 30, label: str | None = None) -> Markup:
    """`<svg>` με ορθογώνια ανά οριζόντια σειρά μαύρων κελιών (μικρό, καθαρό στην εκτύπωση)."""
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=2)
    qr.add_data(text)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    n = len(matrix)
    rects: list[str] = []
    for y, row in enumerate(matrix):
        x = 0
        while x < n:
            if row[x]:
                start = x
                while x < n and row[x]:
                    x += 1
                rects.append(f'<rect x="{start}" y="{y}" width="{x - start}" height="1"/>')
            else:
                x += 1
    title = f"<title>{Markup.escape(label)}</title>" if label else ""
    svg = (
        f'<svg class="qr" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" '
        f'width="{size_mm}mm" height="{size_mm}mm" role="img" shape-rendering="crispEdges">'
        f'{title}<rect width="{n}" height="{n}" fill="#fff"/>'
        f'<g fill="#000">{"".join(rects)}</g></svg>'
    )
    return Markup(svg)

"""FastAPI app factory και endpoint `/health`.

Εκκίνηση: `uvicorn --factory app.main:create_app` (οι ρυθμίσεις φορτώνονται στην κλήση,
όχι στο import).
"""

import logging

from fastapi import FastAPI

from app import __version__
from app.config import Settings, get_settings
from app.log import setup_logging

log = logging.getLogger("app")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Δημιουργεί την εφαρμογή FastAPI με τις δοσμένες (ή τις φορτωμένες) ρυθμίσεις."""
    settings = settings or get_settings()
    setup_logging(settings.logging)

    app = FastAPI(
        title="Μητρώο ΤΠΕ",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = settings

    @app.get("/health", include_in_schema=False)
    def health() -> dict[str, object]:
        """Έλεγχος λειτουργίας — ανοιχτό χωρίς σύνδεση (FR-AUTH-04)."""
        return {"ok": True, "version": __version__}

    log.info(
        "Μητρώο ΤΠΕ %s (%s) — ρυθμίσεις: %s", __version__, settings.app.env, settings.config_file
    )
    return app

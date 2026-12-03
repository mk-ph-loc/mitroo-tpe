"""FastAPI app factory και endpoint `/health`."""

from fastapi import FastAPI

from app import __version__


def create_app() -> FastAPI:
    """Δημιουργεί την εφαρμογή FastAPI."""
    app = FastAPI(
        title="Μητρώο ΤΠΕ",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.get("/health", include_in_schema=False)
    def health() -> dict[str, object]:
        """Έλεγχος λειτουργίας — ανοιχτό χωρίς σύνδεση (FR-AUTH-04)."""
        return {"ok": True, "version": __version__}

    return app


app = create_app()

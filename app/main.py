"""FastAPI app factory και endpoint `/health`.

Εκκίνηση: `uvicorn --factory app.main:create_app` (οι ρυθμίσεις φορτώνονται στην κλήση,
όχι στο import).
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app import __version__
from app.config import Settings, get_settings
from app.db.session import make_engine, make_session_factory
from app.log import setup_logging
from app.services.auth import LoginThrottle
from app.web import (
    assets,
    attachments,
    auth,
    campaigns,
    home,
    inventory,
    inventory_reports,
    lab,
    locations,
    pending,
    reports,
    tech,
)
from app.web.deps import STATIC_DIR, templates
from app.web.security import (
    SESSION_COOKIE,
    AuthMiddleware,
    SecurityHeadersMiddleware,
    csrf_protect,
)

log = logging.getLogger("app")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Δημιουργεί την εφαρμογή FastAPI με τις δοσμένες (ή τις φορτωμένες) ρυθμίσεις."""
    settings = settings or get_settings()
    setup_logging(settings.logging)
    engine = make_engine(settings.paths.db)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        engine.dispose()

    app = FastAPI(
        title="Μητρώο ΤΠΕ",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
        dependencies=[Depends(csrf_protect)],  # CSRF σε κάθε POST/PUT/PATCH/DELETE
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)
    app.state.login_throttle = LoginThrottle()
    templates.env.globals["app_timezone"] = settings.app.timezone

    # Σειρά: το τελευταίο add_middleware είναι το εξωτερικό → Headers ⟶ Session ⟶ Auth.
    app.add_middleware(AuthMiddleware)
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.app.secret_key.get_secret_value(),
        session_cookie=SESSION_COOKIE,
        max_age=settings.app.session_minutes * 60,
        same_site="lax",
        https_only=False,  # μόνο LAN μέσω HTTP (NFR-06)
    )
    app.add_middleware(SecurityHeadersMiddleware)  # CSP σε κάθε απάντηση, και στις ανακατευθύνσεις

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> FileResponse:
        return FileResponse(STATIC_DIR / "img" / "favicon.svg", media_type="image/svg+xml")

    @app.get("/health", include_in_schema=False)
    def health() -> dict[str, object]:
        """Έλεγχος λειτουργίας — ανοιχτό χωρίς σύνδεση (FR-AUTH-04)."""
        return {"ok": True, "version": __version__}

    app.include_router(auth.router)
    app.include_router(home.router)
    app.include_router(assets.router)
    app.include_router(attachments.router)
    app.include_router(locations.router)
    app.include_router(inventory_reports.router)  # πριν από /reports/{code}, /campaigns/{id}
    app.include_router(campaigns.router)
    app.include_router(pending.router)  # πριν από το /inventory/{id}
    app.include_router(inventory.router)
    app.include_router(reports.router)
    app.include_router(tech.router)
    app.include_router(lab.router)

    log.info(
        "Μητρώο ΤΠΕ %s (%s) — ρυθμίσεις: %s", __version__, settings.app.env, settings.config_file
    )
    return app

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request, Response

from app.core.config import get_settings
from app.core.db import init_db
from app.core.errors import problem, register_error_handlers
from app.modules.auth.router import public_router as auth_public_router
from app.modules.auth.router import router as auth_router

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def create_app() -> FastAPI:
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        client = await init_db(settings)
        yield
        await client.close()

    show_docs = settings.environment != "production"
    app = FastAPI(
        title="Atiende API",
        lifespan=lifespan,
        docs_url="/api/docs" if show_docs else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if show_docs else None,
    )
    register_error_handlers(app)

    @app.middleware("http")
    async def check_origin(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # CSRF (ADR 0015): browsers always send Origin on these methods. Servers such as the
        # WhatsApp webhook send none and authenticate in another way.
        origin = request.headers.get("origin")
        if request.method in UNSAFE_METHODS and origin and origin not in settings.allowed_origins:
            return problem(request, 403, "Origin not allowed.")
        return await call_next(request)

    api = APIRouter(prefix="/api/v1")

    @api.get("/health", tags=["health"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    api.include_router(auth_public_router)
    api.include_router(auth_router)
    app.include_router(api)
    return app

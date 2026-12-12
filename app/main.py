from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request, Response

from app.core import rate_limit
from app.core.config import get_settings
from app.core.db import init_db
from app.core.errors import TooManyRequests, problem, register_error_handlers
from app.core.redis import close_redis
from app.core.security import is_allowed_origin
from app.modules.appointments.router import router as appointments_router
from app.modules.auth.router import public_router as auth_public_router
from app.modules.auth.router import router as auth_router
from app.modules.companies.router import invitation_router, team_router
from app.modules.companies.router import router as company_router
from app.modules.conversations.router import router as conversations_router
from app.modules.conversations.socket import router as panel_socket_router
from app.modules.knowledge.router import router as knowledge_router
from app.modules.usage.router import router as usage_router
from app.modules.whatsapp.router import simulator_router, webhook_router

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
WEBHOOK_PREFIX = "/api/v1/webhooks/"


def create_app() -> FastAPI:
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        client = await init_db(settings)
        yield
        await client.close()
        await close_redis()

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
        if request.method in UNSAFE_METHODS and origin and not is_allowed_origin(origin):
            return problem(request, 403, "Origin not allowed.")
        return await call_next(request)

    @app.middleware("http")
    async def limit_per_ip(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # The WhatsApp webhook comes from Meta's servers and has its own signature check.
        path = request.url.path
        if path.startswith("/api/") and not path.startswith(WEBHOOK_PREFIX):
            client_ip = request.client.host if request.client else "unknown"
            try:
                await rate_limit.hit(f"ip:{client_ip}", limit=300, window_seconds=60)
            except TooManyRequests as exc:
                return problem(request, 429, exc.detail, exc.headers)
        return await call_next(request)

    api = APIRouter(prefix="/api/v1")

    @api.get("/health", tags=["health"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    api.include_router(auth_public_router)
    api.include_router(auth_router)
    api.include_router(conversations_router)
    api.include_router(panel_socket_router)
    api.include_router(invitation_router)
    api.include_router(company_router)
    api.include_router(team_router)
    api.include_router(knowledge_router)
    api.include_router(usage_router)
    api.include_router(appointments_router)
    api.include_router(webhook_router)
    if settings.environment != "production":
        api.include_router(simulator_router)
    app.include_router(api)
    return app

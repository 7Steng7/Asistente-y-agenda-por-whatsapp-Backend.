"""Session check for private endpoints (ADR 0015)."""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Cookie, Depends

from app.core import rate_limit
from app.core.config import get_settings
from app.core.errors import Forbidden, Unauthorized
from app.core.security import decode_session_token
from app.modules.auth import service
from app.modules.auth.models import Role
from app.modules.auth.schemas import CurrentUser

SESSION_COOKIE = "atiende_session"


async def authenticate(session_token: str | None) -> CurrentUser:
    """Signature and expiry first, so a forged cookie never reaches the database."""
    if not session_token:
        raise Unauthorized
    secret = get_settings().session_secret.get_secret_value()
    return await service.resolve_session(decode_session_token(session_token, secret))


async def get_current_user(
    session_token: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
) -> CurrentUser:
    user = await authenticate(session_token)
    await rate_limit.hit(f"company:{user.company_id}", limit=600, window_seconds=60)
    return user


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]


def require_role(*roles: Role) -> Callable[[CurrentUser], Awaitable[CurrentUser]]:
    """Usage: `user: Annotated[CurrentUser, Depends(require_role("owner"))]`."""

    async def check(user: CurrentUserDep) -> CurrentUser:
        if user.role not in roles:
            raise Forbidden
        return user

    return check

from fastapi import APIRouter, Depends, Request, Response, status

from app.core import rate_limit
from app.core.config import get_settings
from app.core.security import encode_session_token
from app.modules.auth import service
from app.modules.auth.dependencies import SESSION_COOKIE, CurrentUserDep, get_current_user
from app.modules.auth.models import User
from app.modules.auth.schemas import CompanyOut, LoginRequest, SessionOut, UserOut
from app.modules.companies.models import Company

public_router = APIRouter(prefix="/auth", tags=["auth"])
router = APIRouter(prefix="/auth", tags=["auth"], dependencies=[Depends(get_current_user)])


def _session_out(user: User, company: Company) -> SessionOut:
    return SessionOut(
        user=UserOut(id=str(user.id), name=user.name, email=user.email, role=user.role),
        company=CompanyOut(id=str(company.id), name=company.name, timezone=company.timezone),
    )


@public_router.post("/login", summary="Log in and receive the session cookie")
async def login(body: LoginRequest, request: Request, response: Response) -> SessionOut:
    client_ip = request.client.host if request.client else "unknown"
    await rate_limit.hit(f"login-ip:{client_ip}", limit=20, window_seconds=60)
    await rate_limit.hit(f"login-email:{body.email.strip().lower()}", limit=10, window_seconds=900)
    result = await service.login(body.email, body.password)
    token = encode_session_token(
        result.session_id,
        issued_at=result.issued_at,
        expires_at=result.expires_at,
        secret=get_settings().session_secret.get_secret_value(),
    )
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(service.SESSION_LIFETIME.total_seconds()),
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )
    return _session_out(result.user, result.company)


@router.get("/session", summary="Current session")
async def current_session(user: CurrentUserDep) -> SessionOut:
    return _session_out(*await service.get_session(user))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="Log out")
async def logout(user: CurrentUserDep, response: Response) -> None:
    await service.logout(user)
    response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="lax")

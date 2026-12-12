"""Login, sessions and users (ADR 0015 and 0016)."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta

from beanie import PydanticObjectId
from pymongo.errors import DuplicateKeyError

from app.core.clock import utcnow
from app.core.config import get_settings
from app.core.errors import Conflict, InvalidCredentials, NotFound, Unauthorized
from app.core.security import (
    check_password_policy,
    hash_password,
    hash_session_id,
    needs_rehash,
    new_session_id,
    spend_password_check_time,
    verify_password,
)
from app.modules.auth.models import Role, Session, User
from app.modules.auth.schemas import CurrentUser
from app.modules.tenants.models import Tenant

SESSION_LIFETIME = timedelta(hours=4)


@dataclass(frozen=True)
class LoginResult:
    user: User
    tenant: Tenant
    session_id: str
    issued_at: datetime
    expires_at: datetime


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _pepper() -> str:
    return get_settings().password_pepper.get_secret_value()


async def _hash(password: str) -> str:
    # Argon2 takes tens of milliseconds of CPU: off the event loop.
    return await asyncio.to_thread(hash_password, password, _pepper())


async def login(email: str, password: str) -> LoginResult:
    # The only lookups without a tenant filter: the tenant comes from the user found here.
    user = await User.find_one(User.email == _normalize_email(email))
    if user is None or not user.is_active:
        await asyncio.to_thread(spend_password_check_time, password, _pepper())
        raise InvalidCredentials
    if not await asyncio.to_thread(verify_password, user.password_hash, password, _pepper()):
        raise InvalidCredentials
    if needs_rehash(user.password_hash):
        await user.set({User.password_hash: await _hash(password)})

    tenant = await Tenant.get(user.tenant_id)
    if tenant is None:
        raise InvalidCredentials

    session_id = new_session_id()
    issued_at = utcnow()
    expires_at = issued_at + SESSION_LIFETIME
    await Session(
        tenant_id=user.tenant_id,
        user_id=user.id,
        token_hash=hash_session_id(session_id),
        created_at=issued_at,
        expires_at=expires_at,
    ).insert()
    return LoginResult(user, tenant, session_id, issued_at, expires_at)


async def resolve_session(session_id: str) -> CurrentUser:
    """For every private request. Raises Unauthorized if the session is no longer valid."""
    session = await Session.find_one(Session.token_hash == hash_session_id(session_id))
    # The TTL index deletes expired sessions about once a minute: check the date as well.
    if session is None or session.expires_at <= utcnow():
        raise Unauthorized
    user = await User.get_scoped(session.tenant_id, session.user_id)
    if user is None or not user.is_active:
        raise Unauthorized
    return CurrentUser(
        session_id=session.id,
        user_id=user.id,
        tenant_id=user.tenant_id,
        role=user.role,
        name=user.name,
        email=user.email,
    )


async def get_session(current: CurrentUser) -> tuple[User, Tenant]:
    user = await User.get_scoped(current.tenant_id, current.user_id)
    tenant = await Tenant.get(current.tenant_id)
    if user is None or tenant is None:
        raise Unauthorized
    return user, tenant


async def logout(current: CurrentUser) -> None:
    await Session.scoped(current.tenant_id, Session.id == current.session_id).delete()


async def revoke_user_sessions(tenant_id: PydanticObjectId, user_id: PydanticObjectId) -> None:
    """After a password, role or membership change: the person must log in again."""
    await Session.scoped(tenant_id, Session.user_id == user_id).delete()


async def create_user(
    tenant_id: PydanticObjectId, *, email: str, name: str, role: Role, password: str
) -> User:
    tenant = await Tenant.get(tenant_id)
    if tenant is None:
        raise NotFound("The business does not exist.")
    email = _normalize_email(email)
    check_password_policy(password, context=[email, name, tenant.name])
    user = User(
        tenant_id=tenant_id, email=email, name=name, role=role, password_hash=await _hash(password)
    )
    try:
        return await user.insert()
    except DuplicateKeyError as exc:
        raise Conflict("Ese correo ya tiene una cuenta.") from exc


async def create_tenant_with_owner(
    *, business_name: str, timezone: str, owner_email: str, owner_name: str, password: str
) -> tuple[Tenant, User]:
    check_password_policy(password, context=[owner_email, owner_name, business_name])
    tenant = await Tenant(name=business_name, timezone=timezone).insert()
    try:
        owner = await create_user(
            tenant.id, email=owner_email, name=owner_name, role="owner", password=password
        )
    except Exception:
        await tenant.delete()
        raise
    return tenant, owner

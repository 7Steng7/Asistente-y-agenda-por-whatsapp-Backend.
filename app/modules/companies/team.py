"""Team members and invitations by link (ADR 0023). No email provider yet."""

import hashlib
import secrets
from datetime import timedelta

from beanie import PydanticObjectId

from app.core.clock import utcnow
from app.core.config import get_settings
from app.core.errors import Conflict, NotFound
from app.modules.auth import service as auth
from app.modules.auth.models import Role, User
from app.modules.auth.schemas import CurrentUser
from app.modules.companies.models import Invitation
from app.modules.companies.schemas import (
    InvitationCreated,
    InvitationOut,
    MemberOut,
    MemberPatch,
    TeamOut,
)

INVITATION_LIFETIME = timedelta(hours=72)
INVALID = "La invitación no es válida o venció."


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def invitation_out(invitation: Invitation) -> InvitationOut:
    return InvitationOut(
        id=str(invitation.id),
        email=invitation.email,
        name=invitation.name,
        role=invitation.role,
        invited_by_name=invitation.invited_by_name,
        created_at=invitation.created_at,
        expires_at=invitation.expires_at,
    )


def member_out(user: User) -> MemberOut:
    return MemberOut(
        id=str(user.id), name=user.name, email=user.email, role=user.role, is_active=user.is_active
    )


async def list_team(company_id: PydanticObjectId) -> TeamOut:
    members = await User.scoped(company_id).sort(+User.name).to_list()
    pending = (
        await Invitation.scoped(
            company_id,
            {"accepted_at": None},
            Invitation.expires_at > utcnow(),
        )
        .sort(-Invitation.created_at)
        .to_list()
    )
    return TeamOut(
        members=[member_out(m) for m in members],
        invitations=[invitation_out(i) for i in pending],
    )


async def invite(current: CurrentUser, *, email: str, name: str, role: Role) -> InvitationCreated:
    email = auth.normalize_email(email)
    if await User.find_one(User.email == email):  # emails are unique across businesses
        raise Conflict("Ese correo ya tiene una cuenta.")
    await Invitation.scoped(
        current.company_id,
        Invitation.email == email,
        {"accepted_at": None},
    ).delete()  # a new link replaces the previous one
    token = secrets.token_urlsafe(32)
    invitation = await Invitation(
        company_id=current.company_id,
        email=email,
        name=name,
        role=role,
        token_hash=_hash(token),
        invited_by=current.user_id,
        invited_by_name=current.name,
        expires_at=utcnow() + INVITATION_LIFETIME,
    ).insert()
    link = f"{get_settings().panel_url.rstrip('/')}/invitacion#token={token}"
    return InvitationCreated(invitation=invitation_out(invitation), link=link)


async def revoke(current: CurrentUser, invitation_id: PydanticObjectId) -> None:
    invitation = await Invitation.get_scoped(current.company_id, invitation_id)
    if invitation is None or invitation.accepted_at is not None:
        raise NotFound("La invitación no existe.")
    await invitation.delete()


async def accept(token: str, password: str) -> User:
    """Public: the token is the only credential. Same answer for unknown, used or expired."""
    invitation = await Invitation.find_one(Invitation.token_hash == _hash(token))
    if invitation is None or invitation.accepted_at is not None:
        raise NotFound(INVALID)
    if invitation.expires_at <= utcnow():
        raise NotFound(INVALID)
    user = await auth.create_user(
        invitation.company_id,
        email=invitation.email,
        name=invitation.name,
        role=invitation.role,
        password=password,
    )
    await invitation.set({Invitation.accepted_at: utcnow()})
    return user


async def update_member(
    current: CurrentUser, user_id: PydanticObjectId, patch: MemberPatch
) -> MemberOut:
    user = await User.get_scoped(current.company_id, user_id)
    if user is None:
        raise NotFound("La persona no existe.")
    role = patch.role or user.role
    is_active = user.is_active if patch.is_active is None else patch.is_active
    if user.role == "owner" and user.is_active and (role != "owner" or not is_active):
        others = await User.scoped(
            current.company_id,
            User.role == "owner",
            User.is_active == True,  # noqa: E712
            User.id != user.id,
        ).count()
        if others == 0:
            raise Conflict("El negocio necesita al menos un dueño activo.")
    if (role, is_active) != (user.role, user.is_active):
        await user.set({User.role: role, User.is_active: is_active})
        await auth.revoke_user_sessions(current.company_id, user.id)
    return member_out(user)

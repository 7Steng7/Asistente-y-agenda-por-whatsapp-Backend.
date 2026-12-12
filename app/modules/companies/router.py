from typing import Annotated

from beanie import PydanticObjectId
from fastapi import APIRouter, Depends, Request, status

from app.core import rate_limit
from app.modules.auth.dependencies import CurrentUserDep, get_current_user, require_role
from app.modules.auth.schemas import CurrentUser
from app.modules.companies import service, team
from app.modules.companies.models import Faq
from app.modules.companies.schemas import (
    AcceptInvitationIn,
    CompanyPatch,
    CompanySettingsOut,
    FaqCreate,
    FaqSuggestionOut,
    InvitationCreated,
    InvitationIn,
    MemberOut,
    MemberPatch,
    TeamOut,
)

Owner = Annotated[CurrentUser, Depends(require_role("owner"))]

router = APIRouter(prefix="/company", tags=["company"], dependencies=[Depends(get_current_user)])
team_router = APIRouter(prefix="/team", tags=["team"], dependencies=[Depends(get_current_user)])
invitation_router = APIRouter(prefix="/auth/invitations", tags=["auth"])


@router.get("", summary="Business settings")
async def get_settings(user: CurrentUserDep) -> CompanySettingsOut:
    return await service.get_settings(user.company_id)


@router.patch("", summary="Change business settings (owner)")
async def update_settings(body: CompanyPatch, user: Owner) -> CompanySettingsOut:
    return await service.update_settings(user, body)


@router.get("/faq-suggestions", summary="Questions the assistant could not answer")
async def faq_suggestions(user: CurrentUserDep) -> list[FaqSuggestionOut]:
    return await service.faq_suggestions(user.company_id)


@router.post("/faq-suggestions/{suggestion_id}/dismiss", status_code=status.HTTP_204_NO_CONTENT)
async def dismiss_suggestion(suggestion_id: str, user: CurrentUserDep) -> None:
    await service.close_suggestion(user, suggestion_id)


@router.post("/faqs", status_code=status.HTTP_201_CREATED, summary="Add a FAQ (owner, reception)")
async def add_faq(body: FaqCreate, user: CurrentUserDep) -> Faq:
    return await service.add_faq(user, body)


@team_router.get("", summary="Members and pending invitations (owner)")
async def list_team(user: Owner) -> TeamOut:
    return await team.list_team(user.company_id)


@team_router.post("/invitations", status_code=status.HTTP_201_CREATED)
async def invite(body: InvitationIn, user: Owner) -> InvitationCreated:
    return await team.invite(user, email=body.email, name=body.name, role=body.role)


@team_router.delete("/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke(invitation_id: PydanticObjectId, user: Owner) -> None:
    await team.revoke(user, invitation_id)


@team_router.patch("/members/{user_id}", summary="Change role or deactivate (owner)")
async def update_member(user_id: PydanticObjectId, body: MemberPatch, user: Owner) -> MemberOut:
    return await team.update_member(user, user_id, body)


@invitation_router.post(
    "/accept", status_code=status.HTTP_201_CREATED, summary="Create the account from a link"
)
async def accept(body: AcceptInvitationIn, request: Request) -> MemberOut:
    client_ip = request.client.host if request.client else "unknown"
    await rate_limit.hit(f"invitation-ip:{client_ip}", limit=20, window_seconds=60)
    user = await team.accept(body.token, body.password)
    return team.member_out(user)

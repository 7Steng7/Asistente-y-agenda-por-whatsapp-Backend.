from typing import Annotated

from fastapi import APIRouter, Depends

from app.modules.auth.dependencies import get_current_user, require_role
from app.modules.auth.schemas import CurrentUser
from app.modules.usage import service
from app.modules.usage.schemas import UsageOut

router = APIRouter(prefix="/usage", tags=["usage"], dependencies=[Depends(get_current_user)])


@router.get("", summary="AI spend this month against the budget (owner)")
async def overview(user: Annotated[CurrentUser, Depends(require_role("owner"))]) -> UsageOut:
    return await service.overview(user.company_id)

from typing import Annotated

from beanie import PydanticObjectId
from fastapi import APIRouter, Depends, Query, status

from app.core.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page
from app.modules.auth.dependencies import CurrentUserDep, get_current_user
from app.modules.knowledge import service
from app.modules.knowledge.schemas import EntryIn, EntryOut

router = APIRouter(
    prefix="/knowledge", tags=["knowledge"], dependencies=[Depends(get_current_user)]
)


@router.get("", summary="Texts the assistant can search, newest first")
async def list_entries(
    user: CurrentUserDep,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> Page[EntryOut]:
    return await service.list_entries(user.company_id, cursor=cursor, limit=limit)


@router.post("", status_code=status.HTTP_201_CREATED, summary="Add a text; indexed in background")
async def create_entry(body: EntryIn, user: CurrentUserDep) -> EntryOut:
    entry = await service.create_entry(user, body.title, body.content)
    return service.entry_out(entry)


@router.delete("/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_entry(entry_id: PydanticObjectId, user: CurrentUserDep) -> None:
    await service.delete_entry(user, entry_id)

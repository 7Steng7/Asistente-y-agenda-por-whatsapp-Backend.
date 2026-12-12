from typing import Annotated

from beanie import PydanticObjectId
from fastapi import APIRouter, Depends, Query, status

from app.core.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page
from app.modules.auth.dependencies import CurrentUserDep, get_current_user
from app.modules.conversations import service
from app.modules.conversations.models import ConversationStatus
from app.modules.conversations.schemas import (
    ConversationDetailOut,
    ConversationOut,
    CountsOut,
    MessageOut,
    ReplyIn,
)

router = APIRouter(
    prefix="/conversations", tags=["conversations"], dependencies=[Depends(get_current_user)]
)
Limit = Annotated[int, Query(ge=1, le=MAX_LIMIT)]


@router.get("", summary="Conversations, newest first")
async def list_conversations(
    user: CurrentUserDep,
    status: ConversationStatus | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    cursor: str | None = None,
    limit: Limit = DEFAULT_LIMIT,
) -> Page[ConversationOut]:
    return await service.list_conversations(
        user.company_id, status=status, q=q, cursor=cursor, limit=limit
    )


@router.get("/counts", summary="Conversations waiting for or handled by a person")
async def counts(user: CurrentUserDep) -> CountsOut:
    return CountsOut(human=await service.count_needing_person(user.company_id))


@router.get("/{conversation_id}", summary="Conversation and customer profile")
async def get_conversation(
    conversation_id: PydanticObjectId, user: CurrentUserDep
) -> ConversationDetailOut:
    return await service.get_detail(user.company_id, conversation_id)


@router.get("/{conversation_id}/messages", summary="Messages, newest first")
async def list_messages(
    conversation_id: PydanticObjectId,
    user: CurrentUserDep,
    cursor: str | None = None,
    limit: Limit = DEFAULT_LIMIT,
) -> Page[MessageOut]:
    return await service.list_messages(user.company_id, conversation_id, cursor=cursor, limit=limit)


@router.post(
    "/{conversation_id}/messages", status_code=status.HTTP_201_CREATED, summary="Reply as a person"
)
async def reply(
    conversation_id: PydanticObjectId, body: ReplyIn, user: CurrentUserDep
) -> MessageOut:
    return service.message_out(
        await service.send_human_message(user, conversation_id, body.content)
    )


@router.post("/{conversation_id}/takeover", status_code=status.HTTP_204_NO_CONTENT)
async def take_over(conversation_id: PydanticObjectId, user: CurrentUserDep) -> None:
    await service.take_over(user, conversation_id)


@router.post("/{conversation_id}/release", status_code=status.HTTP_204_NO_CONTENT)
async def release(conversation_id: PydanticObjectId, user: CurrentUserDep) -> None:
    await service.release(user, conversation_id)


@router.post("/{conversation_id}/close", status_code=status.HTTP_204_NO_CONTENT)
async def close(conversation_id: PydanticObjectId, user: CurrentUserDep) -> None:
    await service.close(user, conversation_id)

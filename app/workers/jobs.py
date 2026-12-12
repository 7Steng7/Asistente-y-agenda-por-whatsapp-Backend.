"""Background jobs. Each one receives ids, never personal data, in its arguments."""

from typing import Any

from beanie import PydanticObjectId

from app.modules.assistant import llm
from app.modules.assistant import service as assistant
from app.modules.knowledge import service as knowledge
from app.modules.knowledge import voyage
from app.modules.whatsapp import client as whatsapp_client
from app.modules.whatsapp import service as whatsapp


async def deliver_message(ctx: dict[str, Any], *, company_id: str, message_id: str) -> None:
    company, message = PydanticObjectId(company_id), PydanticObjectId(message_id)
    try:
        await whatsapp.deliver(company, message)
    except whatsapp_client.TemporaryError:
        if _last_attempt(ctx):
            await whatsapp.give_up_delivery(company, message)
            return
        raise


async def reply_to_customer(ctx: dict[str, Any], *, company_id: str, conversation_id: str) -> None:
    company, conversation = PydanticObjectId(company_id), PydanticObjectId(conversation_id)
    try:
        await assistant.reply(company, conversation)
    except llm.TemporaryError:
        if _last_attempt(ctx):
            await assistant.give_up(company, conversation)
            return
        raise


async def index_knowledge(ctx: dict[str, Any], *, company_id: str, entry_id: str) -> None:
    company, entry = PydanticObjectId(company_id), PydanticObjectId(entry_id)
    try:
        await knowledge.index_entry(company, entry)
    except voyage.TemporaryError:
        if _last_attempt(ctx):
            await knowledge.mark_failed(company, entry)
            return
        raise


def _last_attempt(ctx: dict[str, Any]) -> bool:
    job = ctx.get("job")
    return job is not None and job.attempts > job.retries

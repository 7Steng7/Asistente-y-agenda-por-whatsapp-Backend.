"""Background jobs. Each one receives ids, never personal data, in its arguments."""

from typing import Any

from beanie import PydanticObjectId

from app.modules.whatsapp import client as whatsapp_client
from app.modules.whatsapp import service as whatsapp


async def deliver_message(ctx: dict[str, Any], *, tenant_id: str, message_id: str) -> None:
    tenant, message = PydanticObjectId(tenant_id), PydanticObjectId(message_id)
    try:
        await whatsapp.deliver(tenant, message)
    except whatsapp_client.TemporaryError:
        job = ctx.get("job")
        if job is not None and job.attempts > job.retries:
            await whatsapp.give_up_delivery(tenant, message)
            return
        raise

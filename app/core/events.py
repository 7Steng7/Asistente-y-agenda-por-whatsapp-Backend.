"""Real-time events for the panel (ADR 0008). One Redis channel per tenant.

Events only say what changed; the panel reads the data again through the API.
"""

import json
from typing import Any

from beanie import PydanticObjectId

from app.core.redis import get_redis


def channel(tenant_id: PydanticObjectId) -> str:
    return f"tenant:{tenant_id}:events"


async def publish(tenant_id: PydanticObjectId, event: dict[str, Any]) -> None:
    await get_redis().publish(channel(tenant_id), json.dumps(event, default=str))

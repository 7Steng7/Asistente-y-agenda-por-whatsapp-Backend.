from datetime import datetime
from typing import Any

from pydantic import BaseModel

from app.modules.conversations.models import Author, DeliveryStatus
from app.modules.conversations.schemas import ReplyIn


class SimulatorMessageIn(ReplyIn):
    pass


class SimulatorSent(BaseModel):
    conversation_id: str


class SimulatorMessage(BaseModel):
    id: str
    author: Author
    content: str
    created_at: datetime
    delivery_status: DeliveryStatus | None
    # What the assistant did: tools, sources, model, tokens and cost.
    trace: dict[str, Any] | None


class SimulatorConversation(BaseModel):
    conversation_id: str | None
    status: str | None
    messages: list[SimulatorMessage]

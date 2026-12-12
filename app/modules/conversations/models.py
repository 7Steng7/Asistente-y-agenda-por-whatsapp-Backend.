from datetime import datetime
from typing import Any, Literal

from beanie import PydanticObjectId
from pydantic import BaseModel, Field
from pymongo import ASCENDING, DESCENDING, IndexModel

from app.core.clock import utcnow
from app.core.scoping import CompanyDocument

ConversationStatus = Literal["bot", "human", "closed"]
Channel = Literal["whatsapp", "simulator"]
Author = Literal["customer", "assistant", "human", "system"]
DeliveryStatus = Literal["pending", "sent", "delivered", "read", "failed"]
Outcome = Literal["appointment_created", "appointment_cancelled"]


class Contact(CompanyDocument):
    wa_id: str
    name: str | None = None
    privacy_notice_sent_at: datetime | None = None
    data_consent_at: datetime | None = None
    created_at: datetime = Field(default_factory=utcnow)

    class Settings:
        name = "contacts"
        indexes = [IndexModel([("company_id", ASCENDING), ("wa_id", ASCENDING)], unique=True)]  # noqa: RUF012


class ContactRef(BaseModel):
    """Copy of the contact inside the conversation, to list and search without joins."""

    id: PydanticObjectId
    name: str | None
    wa_id: str
    phone: str  # masked for display


class Assignee(BaseModel):
    id: PydanticObjectId
    name: str


class LastMessage(BaseModel):
    content: str
    created_at: datetime


class Proposal(BaseModel):
    """A change the assistant offered and the customer still has to accept (ADR 0022)."""

    action: Literal["book", "reschedule", "cancel"]
    summary: str
    service_id: str | None = None
    appointment_id: PydanticObjectId | None = None
    starts_at: datetime | None = None
    created_at: datetime
    # Latest customer message when it was offered: confirming needs a newer one.
    after_message_id: PydanticObjectId


class Conversation(CompanyDocument):
    contact: ContactRef
    channel: Channel = "whatsapp"
    status: ConversationStatus = "bot"
    assigned_to: Assignee | None = None
    outcome: Outcome | None = None
    last_message: LastMessage
    last_message_at: datetime
    last_customer_message_at: datetime | None = None
    # Times the assistant saw the customer try to change its rules.
    manipulation_flags: int = 0
    proposal: Proposal | None = None
    created_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime

    class Settings:
        name = "conversations"
        indexes = [  # noqa: RUF012
            IndexModel(
                [("company_id", ASCENDING), ("last_message_at", DESCENDING), ("_id", DESCENDING)]
            ),
            IndexModel(
                [("company_id", ASCENDING), ("status", ASCENDING), ("last_message_at", DESCENDING)]
            ),
            IndexModel(
                [("company_id", ASCENDING), ("contact.id", ASCENDING), ("status", ASCENDING)]
            ),
            IndexModel([("expires_at", ASCENDING)], expireAfterSeconds=0),
        ]


class Message(CompanyDocument):
    conversation_id: PydanticObjectId
    author: Author
    author_name: str | None = None
    content: str
    wa_message_id: str | None = None
    source: str | None = None
    unanswered: bool = False
    # The team already turned this unanswered question into a FAQ, or dismissed it.
    suggestion_closed: bool = False
    delivery_status: DeliveryStatus | None = None
    # What the assistant did to answer (tools, sources, tokens). Shown in the simulator.
    trace: dict[str, Any] | None = None
    created_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime

    class Settings:
        name = "messages"
        indexes = [  # noqa: RUF012
            IndexModel(
                [
                    ("company_id", ASCENDING),
                    ("conversation_id", ASCENDING),
                    ("created_at", DESCENDING),
                    ("_id", DESCENDING),
                ]
            ),
            # Idempotency of the WhatsApp webhook: Meta ids are unique across businesses.
            IndexModel(
                [("wa_message_id", ASCENDING)],
                unique=True,
                partialFilterExpression={"wa_message_id": {"$type": "string"}},
            ),
            IndexModel([("expires_at", ASCENDING)], expireAfterSeconds=0),
        ]

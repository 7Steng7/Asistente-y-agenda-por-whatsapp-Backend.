from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.modules.conversations.models import (
    Author,
    ConversationStatus,
    DeliveryStatus,
    Outcome,
)


class ContactOut(BaseModel):
    id: str
    name: str | None
    phone: str


class AssigneeOut(BaseModel):
    id: str
    name: str


class LastMessageOut(BaseModel):
    content: str
    created_at: datetime


class ConversationOut(BaseModel):
    id: str
    contact: ContactOut
    status: ConversationStatus
    assigned_to: AssigneeOut | None
    outcome: Outcome | None
    last_message: LastMessageOut


class NextAppointment(BaseModel):
    service: str
    starts_at: datetime


class CustomerProfile(BaseModel):
    customer_since: datetime
    next_appointment: NextAppointment | None
    conversation_count: int
    attended_appointment_count: int
    data_consent_at: datetime | None
    retention_days: int


class ConversationDetailOut(ConversationOut):
    profile: CustomerProfile


class MessageOut(BaseModel):
    id: str
    author: Author
    author_name: str | None
    content: str
    created_at: datetime
    source: str | None
    unanswered: bool
    delivery_status: DeliveryStatus | None


class CountsOut(BaseModel):
    human: int


class ReplyIn(BaseModel):
    content: str = Field(max_length=4096)  # limit of a WhatsApp text message

    @field_validator("content")
    @classmethod
    def not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be empty")
        return value

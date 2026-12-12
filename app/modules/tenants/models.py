from datetime import datetime

from beanie import Document
from pydantic import BaseModel, Field
from pymongo import ASCENDING, IndexModel

from app.core.clock import utcnow


class Faq(BaseModel):
    question: str
    answer: str


class Tenant(Document):
    """A business. The only collection without tenant_id: it is the tenant."""

    name: str
    timezone: str
    retention_days: int = 90
    # Number the business connected in Meta. Webhook messages are routed by it.
    whatsapp_phone_number_id: str | None = None
    # What the assistant may tell customers. Anything else goes to a person (ADR 0009).
    about: str = ""
    faqs: list[Faq] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)

    class Settings:
        name = "tenants"
        indexes = [  # noqa: RUF012
            IndexModel(
                [("whatsapp_phone_number_id", ASCENDING)],
                unique=True,
                partialFilterExpression={"whatsapp_phone_number_id": {"$type": "string"}},
            )
        ]

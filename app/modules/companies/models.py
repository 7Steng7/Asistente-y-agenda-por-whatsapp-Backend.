import secrets
from datetime import datetime, time
from typing import Literal

from beanie import Document, PydanticObjectId
from pydantic import BaseModel, Field, field_validator, model_validator
from pymongo import ASCENDING, IndexModel

from app.core.clock import utcnow
from app.core.scoping import CompanyDocument
from app.modules.auth.models import Role

Weekday = Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
WEEKDAYS: list[Weekday] = [
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
]


class TimeRange(BaseModel):
    """Opening hours of one block, "HH:MM" in the business time zone (BSON has no time type)."""

    start: str
    end: str

    @field_validator("start", "end")
    @classmethod
    def on_grid(cls, value: str) -> str:
        try:
            parsed = time.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("Usa el formato HH:MM.") from exc
        if parsed.minute % 15 or parsed.second:
            raise ValueError("Los horarios van en múltiplos de 15 minutos.")
        return parsed.strftime("%H:%M")

    @model_validator(mode="after")
    def ordered(self) -> "TimeRange":
        if self.end_time <= self.start_time:
            raise ValueError("La hora de cierre debe ser posterior a la de apertura.")
        return self

    @property
    def start_time(self) -> time:
        return time.fromisoformat(self.start)

    @property
    def end_time(self) -> time:
        return time.fromisoformat(self.end)


class Service(BaseModel):
    id: str = Field(default_factory=lambda: secrets.token_hex(4))
    name: str
    duration_minutes: int = Field(ge=5, le=480)
    price: int | None = Field(default=None, ge=0)  # in the local currency, without decimals
    description: str = ""


class BookingRules(BaseModel):
    min_notice_minutes: int = Field(default=60, ge=0)
    max_days_ahead: int = Field(default=60, ge=1, le=365)


class Faq(BaseModel):
    question: str
    answer: str


class Company(Document):
    """A business. The only collection without company_id: it is the company."""

    name: str
    timezone: str
    retention_days: int = 90
    # Number the business connected in Meta. Webhook messages are routed by it.
    whatsapp_phone_number_id: str | None = None
    # What the assistant may tell customers. Anything else goes to a person (ADR 0009).
    about: str = ""
    faqs: list[Faq] = Field(default_factory=list)
    # Scheduling (ADR 0022). One agenda per business in the MVP.
    services: list[Service] = Field(default_factory=list)
    opening_hours: dict[Weekday, list[TimeRange]] = Field(default_factory=dict)
    booking: BookingRules = Field(default_factory=BookingRules)
    # Set by the platform, not by the business: the platform pays for the AI (ADR 0024).
    ai_monthly_budget_usd: float = 10.0
    created_at: datetime = Field(default_factory=utcnow)

    class Settings:
        name = "companies"
        indexes = [  # noqa: RUF012
            IndexModel(
                [("whatsapp_phone_number_id", ASCENDING)],
                unique=True,
                partialFilterExpression={"whatsapp_phone_number_id": {"$type": "string"}},
            )
        ]


class Invitation(CompanyDocument):
    """A link to join a business (ADR 0023). Only the SHA-256 of the token is stored."""

    email: str
    name: str
    role: Role
    token_hash: str
    invited_by: PydanticObjectId
    invited_by_name: str
    created_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime
    accepted_at: datetime | None = None

    class Settings:
        name = "invitations"
        indexes = [  # noqa: RUF012
            IndexModel([("token_hash", ASCENDING)], unique=True),
            IndexModel([("company_id", ASCENDING), ("email", ASCENDING)]),
            # Old invitations disappear a month after they expire.
            IndexModel([("expires_at", ASCENDING)], expireAfterSeconds=30 * 24 * 3600),
        ]

import itertools
from datetime import datetime
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.modules.auth.models import Role
from app.modules.companies.models import BookingRules, Faq, Service, TimeRange, Weekday


def _text(max_length: int, min_length: int = 1):
    return Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=min_length, max_length=max_length)
    ]


class ServiceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: Annotated[str, StringConstraints(pattern=r"^[a-z0-9_-]{1,40}$")] | None = None
    name: _text(80)
    duration_minutes: int = Field(ge=5, le=480)
    price: int | None = Field(default=None, ge=0, le=100_000_000)
    description: _text(500, 0) = ""


class FaqIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: _text(200)
    answer: _text(2000)


class CompanyPatch(BaseModel):
    """Only the fields sent change. The WhatsApp number is not editable from the panel."""

    model_config = ConfigDict(extra="forbid")

    name: _text(100) | None = None
    timezone: str | None = None
    about: _text(4000, 0) | None = None
    faqs: list[FaqIn] | None = Field(default=None, max_length=100)
    services: list[ServiceIn] | None = Field(default=None, max_length=30)
    opening_hours: dict[Weekday, list[TimeRange]] | None = None
    booking: BookingRules | None = None
    retention_days: int | None = Field(default=None, ge=30, le=365)

    @field_validator("timezone")
    @classmethod
    def known_zone(cls, value: str | None) -> str | None:
        if value is None:
            return value
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("Zona horaria desconocida.") from exc
        return value

    @field_validator("services")
    @classmethod
    def unique_ids(cls, value: list[ServiceIn] | None) -> list[ServiceIn] | None:
        ids = [s.id for s in value or [] if s.id]
        if len(ids) != len(set(ids)):
            raise ValueError("Dos servicios tienen el mismo id.")
        return value

    @field_validator("opening_hours")
    @classmethod
    def no_overlaps(
        cls, value: dict[Weekday, list[TimeRange]] | None
    ) -> dict[Weekday, list[TimeRange]] | None:
        for blocks in (value or {}).values():
            if len(blocks) > 6:
                raise ValueError("Máximo 6 bloques por día.")
            ordered = sorted(blocks, key=lambda b: b.start_time)
            for before, after in itertools.pairwise(ordered):
                if after.start_time < before.end_time:
                    raise ValueError("Los bloques de un día no pueden cruzarse.")
        return value


class CompanySettingsOut(BaseModel):
    id: str
    name: str
    timezone: str
    about: str
    faqs: list[Faq]
    services: list[Service]
    opening_hours: dict[Weekday, list[TimeRange]]
    booking: BookingRules
    retention_days: int
    whatsapp_connected: bool


class FaqCreate(FaqIn):
    suggestion_id: str | None = None


class FaqSuggestionOut(BaseModel):
    id: str  # the assistant message that could not answer
    question: str
    conversation_id: str
    created_at: datetime


# --- Team ------------------------------------------------------------------------------------


Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    ),
]


class InvitationIn(BaseModel):
    email: Email
    name: _text(100)
    role: Role


class InvitationOut(BaseModel):
    id: str
    email: str
    name: str
    role: Role
    invited_by_name: str
    created_at: datetime
    expires_at: datetime


class InvitationCreated(BaseModel):
    invitation: InvitationOut
    # Shown once: share it with the person. The token travels after "#", never to a server log.
    link: str


class MemberOut(BaseModel):
    id: str
    name: str
    email: str
    role: Role
    is_active: bool


class TeamOut(BaseModel):
    members: list[MemberOut]
    invitations: list[InvitationOut]


class MemberPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Role | None = None
    is_active: bool | None = None


class AcceptInvitationIn(BaseModel):
    token: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    password: Annotated[str, StringConstraints(max_length=1024)]

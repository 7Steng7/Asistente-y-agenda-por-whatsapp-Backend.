from datetime import datetime
from typing import Literal

from beanie import PydanticObjectId
from pydantic import Field
from pymongo import ASCENDING, IndexModel

from app.core.clock import utcnow
from app.core.scoping import CompanyDocument

AppointmentStatus = Literal["confirmed", "rescheduled", "cancelled"]
CreatedBy = Literal["assistant", "staff"]


class Appointment(CompanyDocument):
    contact_id: PydanticObjectId
    contact_name: str | None = None
    service_id: str
    service_name: str
    duration_minutes: int
    starts_at: datetime
    ends_at: datetime
    status: AppointmentStatus = "confirmed"
    created_by: CreatedBy
    created_by_name: str | None = None
    conversation_id: PydanticObjectId | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    class Settings:
        name = "appointments"
        indexes = [  # noqa: RUF012
            IndexModel([("company_id", ASCENDING), ("starts_at", ASCENDING)]),
            IndexModel(
                [("company_id", ASCENDING), ("contact_id", ASCENDING), ("starts_at", ASCENDING)]
            ),
        ]


class AppointmentSlot(CompanyDocument):
    """One 15-minute block taken by an appointment. The unique index stops double booking."""

    starts_at: datetime
    appointment_id: PydanticObjectId

    class Settings:
        name = "appointment_slots"
        indexes = [  # noqa: RUF012
            IndexModel([("company_id", ASCENDING), ("starts_at", ASCENDING)], unique=True),
            IndexModel([("company_id", ASCENDING), ("appointment_id", ASCENDING)]),
        ]

from datetime import date, datetime

from pydantic import AwareDatetime, BaseModel

from app.modules.appointments.models import AppointmentStatus, CreatedBy


class AvailabilityOut(BaseModel):
    service_id: str
    date: date
    starts: list[datetime]  # UTC


class AppointmentIn(BaseModel):
    contact_id: str
    service_id: str
    starts_at: AwareDatetime


class RescheduleIn(BaseModel):
    starts_at: AwareDatetime


class AppointmentOut(BaseModel):
    id: str
    contact_id: str
    contact_name: str | None
    service_id: str
    service_name: str
    starts_at: datetime
    ends_at: datetime
    status: AppointmentStatus
    created_by: CreatedBy
    created_by_name: str | None
    conversation_id: str | None

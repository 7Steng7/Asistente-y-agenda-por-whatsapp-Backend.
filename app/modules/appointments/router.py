from datetime import date, timedelta
from typing import Annotated

from beanie import PydanticObjectId
from fastapi import APIRouter, Depends, Query, status
from pydantic import AwareDatetime

from app.core.errors import BadRequest, NotFound
from app.modules.appointments import service
from app.modules.appointments.models import Appointment
from app.modules.appointments.schemas import (
    AppointmentIn,
    AppointmentOut,
    AvailabilityOut,
    RescheduleIn,
)
from app.modules.auth.dependencies import CurrentUserDep, get_current_user
from app.modules.companies.models import Company

router = APIRouter(tags=["appointments"], dependencies=[Depends(get_current_user)])
MAX_RANGE = timedelta(days=62)


def appointment_out(appointment: Appointment) -> AppointmentOut:
    return AppointmentOut(
        id=str(appointment.id),
        contact_id=str(appointment.contact_id),
        contact_name=appointment.contact_name,
        service_id=appointment.service_id,
        service_name=appointment.service_name,
        starts_at=appointment.starts_at,
        ends_at=appointment.ends_at,
        status=appointment.status,
        created_by=appointment.created_by,
        created_by_name=appointment.created_by_name,
        conversation_id=str(appointment.conversation_id) if appointment.conversation_id else None,
    )


@router.get("/availability", summary="Free start times for a service on a local date")
async def availability(
    user: CurrentUserDep, service_id: Annotated[str, Query(max_length=50)], date: date
) -> AvailabilityOut:
    company = await Company.get(user.company_id)
    if company is None:
        raise NotFound("El negocio no existe.")
    starts = await service.available_starts(company, service_id, date)
    return AvailabilityOut(service_id=service_id, date=date, starts=starts)


@router.get("/appointments", summary="Appointments starting in a range (at most 62 days)")
async def list_appointments(
    user: CurrentUserDep,
    start: Annotated[AwareDatetime, Query(alias="from")],
    end: Annotated[AwareDatetime, Query(alias="to")],
) -> list[AppointmentOut]:
    if not timedelta(0) < end - start <= MAX_RANGE:
        raise BadRequest("El rango debe ser positivo y de máximo 62 días.")
    found = await service.list_appointments(user.company_id, start, end)
    return [appointment_out(a) for a in found]


@router.post("/appointments", status_code=status.HTTP_201_CREATED)
async def book(body: AppointmentIn, user: CurrentUserDep) -> AppointmentOut:
    try:
        contact_id = PydanticObjectId(body.contact_id)
    except Exception as exc:
        raise NotFound("El cliente no existe.") from exc
    appointment = await service.book(
        user.company_id,
        contact_id=contact_id,
        service_id=body.service_id,
        starts_at=body.starts_at,
        created_by="staff",
        created_by_name=user.name,
    )
    return appointment_out(appointment)


@router.patch("/appointments/{appointment_id}", summary="Move an appointment")
async def reschedule(
    appointment_id: PydanticObjectId, body: RescheduleIn, user: CurrentUserDep
) -> AppointmentOut:
    moved = await service.reschedule(user.company_id, appointment_id, body.starts_at)
    return appointment_out(moved)


@router.delete("/appointments/{appointment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def cancel(appointment_id: PydanticObjectId, user: CurrentUserDep) -> None:
    await service.cancel(user.company_id, appointment_id)

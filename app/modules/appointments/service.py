"""Availability and bookings (ADR 0022). Double booking is stopped by the database.

Every appointment takes its 15-minute blocks in `appointment_slots`, which has a unique
index per business and start time. Bookings run in a transaction with the appointment.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from beanie import PydanticObjectId
from pymongo.errors import BulkWriteError, DuplicateKeyError, OperationFailure

from app.core import clock, events
from app.core.errors import Conflict, NotFound
from app.modules.appointments.models import (
    Appointment,
    AppointmentSlot,
    AppointmentStatus,
    CreatedBy,
)
from app.modules.companies.models import WEEKDAYS, Company, Service
from app.modules.conversations.models import Contact

SLOT = timedelta(minutes=15)
TAKEN = "Ese horario ya no está disponible."


class SchedulingError(Conflict):
    """The time or the change breaks a scheduling rule. The message is shown to people."""


# --- Availability ----------------------------------------------------------------------------


def find_service(company: Company, service_id: str) -> Service:
    for service in company.services:
        if service.id == service_id:
            return service
    raise SchedulingError("Ese servicio no existe.")


async def available_starts(company: Company, service_id: str, day: date) -> list[datetime]:
    """Free start times for a service on a local date, in UTC."""
    service = find_service(company, service_id)
    zone = ZoneInfo(company.timezone)
    now = clock.utcnow()
    if day < now.astimezone(zone).date() or day > _last_day(company, now):
        return []
    duration = timedelta(minutes=service.duration_minutes)
    earliest = now + timedelta(minutes=company.booking.min_notice_minutes)

    candidates = []
    for block in company.opening_hours.get(WEEKDAYS[day.weekday()], []):
        start = datetime.combine(day, block.start_time, zone)
        end = datetime.combine(day, block.end_time, zone)
        while start + duration <= end:
            if start >= earliest:
                candidates.append(start.astimezone(UTC))
            start += SLOT
    if not candidates:
        return []

    taken = {
        slot.starts_at
        for slot in await AppointmentSlot.scoped(
            company.id,
            AppointmentSlot.starts_at >= candidates[0],
            AppointmentSlot.starts_at < candidates[-1] + duration,
        ).to_list()
    }
    return [c for c in candidates if not taken.intersection(_blocks(c, duration))]


def _blocks(start: datetime, duration: timedelta) -> list[datetime]:
    blocks, current = [], start
    while current < start + duration:
        blocks.append(current)
        current += SLOT
    return blocks


def _last_day(company: Company, now: datetime) -> date:
    today = now.astimezone(ZoneInfo(company.timezone)).date()
    return today + timedelta(days=company.booking.max_days_ahead)


def check_start(company: Company, service: Service, starts_at: datetime) -> None:
    """Raises SchedulingError if the time breaks a rule. Does not look at other bookings."""
    now = clock.utcnow()
    notice = company.booking.min_notice_minutes
    if starts_at < now + timedelta(minutes=notice):
        raise SchedulingError(f"La cita necesita al menos {notice} minutos de anticipación.")
    zone = ZoneInfo(company.timezone)
    local = starts_at.astimezone(zone)
    if local.date() > _last_day(company, now):
        raise SchedulingError(
            f"Se agenda con máximo {company.booking.max_days_ahead} días de anticipación."
        )
    end = local + timedelta(minutes=service.duration_minutes)
    on_grid = local.minute % 15 == 0 and local.second == 0 and local.microsecond == 0
    inside = any(
        datetime.combine(local.date(), block.start_time, zone) <= local
        and end <= datetime.combine(local.date(), block.end_time, zone)
        for block in company.opening_hours.get(WEEKDAYS[local.weekday()], [])
    )
    if not (on_grid and inside):
        raise SchedulingError("Ese horario está fuera del horario de atención.")


# --- Changes ---------------------------------------------------------------------------------


async def book(
    company_id: PydanticObjectId,
    *,
    contact_id: PydanticObjectId,
    service_id: str,
    starts_at: datetime,
    created_by: CreatedBy,
    created_by_name: str | None = None,
    conversation_id: PydanticObjectId | None = None,
) -> Appointment:
    company = await _company(company_id)
    contact = await Contact.get_scoped(company_id, contact_id)
    if contact is None:
        raise NotFound("El cliente no existe.")
    service = find_service(company, service_id)
    starts_at = starts_at.astimezone(UTC)
    check_start(company, service, starts_at)
    duration = timedelta(minutes=service.duration_minutes)
    appointment = Appointment(
        company_id=company_id,
        contact_id=contact.id,
        contact_name=contact.name,
        service_id=service.id,
        service_name=service.name,
        duration_minutes=service.duration_minutes,
        starts_at=starts_at,
        ends_at=starts_at + duration,
        created_by=created_by,
        created_by_name=created_by_name,
        conversation_id=conversation_id,
    )

    async def work(session: Any) -> Appointment:
        await appointment.insert(session=session)
        await _take_blocks(appointment, session)
        return appointment

    await _in_transaction(work)
    await _announce(appointment)
    return appointment


async def reschedule(
    company_id: PydanticObjectId,
    appointment_id: PydanticObjectId,
    starts_at: datetime,
    *,
    contact_id: PydanticObjectId | None = None,
) -> Appointment:
    company = await _company(company_id)
    appointment = await get_appointment(company_id, appointment_id, contact_id=contact_id)
    if appointment.status == "cancelled":
        raise SchedulingError("La cita está cancelada.")
    starts_at = starts_at.astimezone(UTC)
    try:
        service = find_service(company, appointment.service_id)
    except SchedulingError:  # the service was removed: keep the booked duration
        service = Service(
            id=appointment.service_id,
            name=appointment.service_name,
            duration_minutes=appointment.duration_minutes,
        )
    check_start(company, service, starts_at)

    async def work(session: Any) -> Appointment:
        await _free_blocks(appointment, session)
        appointment.starts_at = starts_at
        appointment.ends_at = starts_at + timedelta(minutes=appointment.duration_minutes)
        appointment.status = "rescheduled"
        appointment.updated_at = clock.utcnow()
        await appointment.save(session=session)
        await _take_blocks(appointment, session)
        return appointment

    await _in_transaction(work)  # rolled back if the new time is taken
    await _announce(appointment)
    return appointment


async def cancel(
    company_id: PydanticObjectId,
    appointment_id: PydanticObjectId,
    *,
    contact_id: PydanticObjectId | None = None,
) -> Appointment:
    appointment = await get_appointment(company_id, appointment_id, contact_id=contact_id)
    if appointment.status == "cancelled":
        return appointment

    async def work(session: Any) -> Appointment:
        await _free_blocks(appointment, session)
        appointment.status = "cancelled"
        appointment.updated_at = clock.utcnow()
        await appointment.save(session=session)
        return appointment

    await _in_transaction(work)
    await _announce(appointment)
    return appointment


async def _take_blocks(appointment: Appointment, session: Any) -> None:
    duration = timedelta(minutes=appointment.duration_minutes)
    await AppointmentSlot.insert_many(
        [
            AppointmentSlot(
                company_id=appointment.company_id, starts_at=block, appointment_id=appointment.id
            )
            for block in _blocks(appointment.starts_at, duration)
        ],
        session=session,
    )


async def _free_blocks(appointment: Appointment, session: Any) -> None:
    await AppointmentSlot.scoped(
        appointment.company_id, AppointmentSlot.appointment_id == appointment.id, session=session
    ).delete(session=session)


async def _in_transaction[T](work: Callable[[Any], Awaitable[T]]) -> T:
    client = Appointment.get_pymongo_collection().database.client
    for attempt in range(3):
        try:
            async with client.start_session() as session, await session.start_transaction():
                return await work(session)
        except (DuplicateKeyError, BulkWriteError) as exc:
            raise SchedulingError(TAKEN) from exc
        except OperationFailure as exc:
            # Two bookings writing the same block at once: one of them gets a write conflict.
            if not exc.has_error_label("TransientTransactionError"):
                raise
            if attempt == 2:
                raise SchedulingError(TAKEN) from exc
    raise SchedulingError(TAKEN)


async def _announce(appointment: Appointment) -> None:
    await events.publish(
        appointment.company_id,
        {"type": "appointment.updated", "appointment_id": str(appointment.id)},
    )


async def _company(company_id: PydanticObjectId) -> Company:
    company = await Company.get(company_id)
    if company is None:
        raise NotFound("El negocio no existe.")
    return company


# --- Reading ---------------------------------------------------------------------------------


async def get_appointment(
    company_id: PydanticObjectId,
    appointment_id: PydanticObjectId,
    *,
    contact_id: PydanticObjectId | None = None,
) -> Appointment:
    """With `contact_id`, only that customer's appointments are found (assistant tools)."""
    filters = [Appointment.id == appointment_id]
    if contact_id is not None:
        filters.append(Appointment.contact_id == contact_id)
    appointment = await Appointment.scoped(company_id, *filters).first_or_none()
    if appointment is None:
        raise NotFound("La cita no existe.")
    return appointment


ACTIVE: list[AppointmentStatus] = ["confirmed", "rescheduled"]


async def list_appointments(
    company_id: PydanticObjectId, start: datetime, end: datetime
) -> list[Appointment]:
    return (
        await Appointment.scoped(
            company_id, Appointment.starts_at >= start, Appointment.starts_at < end
        )
        .sort(+Appointment.starts_at)
        .limit(500)
        .to_list()
    )


async def upcoming_for_contact(
    company_id: PydanticObjectId, contact_id: PydanticObjectId
) -> list[Appointment]:
    return (
        await Appointment.scoped(
            company_id,
            Appointment.contact_id == contact_id,
            Appointment.starts_at >= clock.utcnow(),
            {"status": {"$in": ACTIVE}},
        )
        .sort(+Appointment.starts_at)
        .limit(10)
        .to_list()
    )


async def attended_count(company_id: PydanticObjectId, contact_id: PydanticObjectId) -> int:
    """Appointments that already ended and were not cancelled."""
    return await Appointment.scoped(
        company_id,
        Appointment.contact_id == contact_id,
        Appointment.ends_at <= clock.utcnow(),
        {"status": {"$in": ACTIVE}},
    ).count()

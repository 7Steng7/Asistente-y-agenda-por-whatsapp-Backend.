import asyncio

import pytest

from app.core.errors import NotFound
from app.modules.appointments import service as appointments
from app.modules.appointments.models import Appointment, AppointmentSlot
from tests.factories import customer_writes
from tests.scheduling import freeze, local, make_clinic

pytestmark = pytest.mark.usefixtures("database")


@pytest.fixture(autouse=True)
def now(monkeypatch):
    freeze(monkeypatch)


async def clinic_and_customer():
    tenant, _ = await make_clinic()
    incoming = await customer_writes(tenant)
    return tenant, incoming.contact


async def book(tenant, contact, starts_at, service_id="cleaning"):
    return await appointments.book(
        tenant.id,
        contact_id=contact.id,
        service_id=service_id,
        starts_at=starts_at,
        created_by="staff",
    )


async def test_booking_takes_the_time(events):
    tenant, contact = await clinic_and_customer()

    appointment = await book(tenant, contact, local(15, 9))

    assert appointment.status == "confirmed"
    assert appointment.service_name == "Limpieza"
    assert appointment.ends_at == local(15, 9, 40)
    assert appointment.contact_name == "Andrea Gómez"
    assert await AppointmentSlot.scoped(tenant.id).count() == 3
    assert {"type": "appointment.updated", "appointment_id": str(appointment.id)} in events


async def test_overlapping_booking_is_refused():
    tenant, contact = await clinic_and_customer()
    await book(tenant, contact, local(15, 9))

    with pytest.raises(appointments.SchedulingError, match="ya no está disponible"):
        await book(tenant, contact, local(15, 9, 30))


async def test_simultaneous_bookings_for_the_same_time_only_one_wins():
    tenant, contact = await clinic_and_customer()

    results = await asyncio.gather(
        *[book(tenant, contact, local(15, 10)) for _ in range(5)], return_exceptions=True
    )

    assert sum(isinstance(r, Appointment) for r in results) == 1
    assert all(isinstance(r, Appointment | appointments.SchedulingError) for r in results), results
    assert await Appointment.scoped(tenant.id).count() == 1
    assert await AppointmentSlot.scoped(tenant.id).count() == 3


@pytest.mark.parametrize(
    ("starts_at", "reason"),
    [
        (local(15, 11, 30), "horario"),  # ends after closing
        (local(15, 9, 10), "horario"),  # not on the 15-minute grid
        (local(20, 9), "horario"),  # Sunday
        (local(14, 6), "anticipación"),  # before now
    ],
)
async def test_times_outside_the_rules_are_refused(starts_at, reason):
    tenant, contact = await clinic_and_customer()

    with pytest.raises(appointments.SchedulingError, match=reason):
        await book(tenant, contact, starts_at)


async def test_reschedule_moves_the_slots():
    tenant, contact = await clinic_and_customer()
    appointment = await book(tenant, contact, local(15, 9))

    moved = await appointments.reschedule(tenant.id, appointment.id, local(15, 10))

    assert moved.status == "rescheduled"
    assert moved.starts_at == local(15, 10)
    other = await book(tenant, contact, local(15, 9), service_id="checkup")
    assert other.starts_at == local(15, 9)


async def test_reschedule_to_a_taken_time_keeps_the_original():
    tenant, contact = await clinic_and_customer()
    first = await book(tenant, contact, local(15, 9))
    await book(tenant, contact, local(15, 10))

    with pytest.raises(appointments.SchedulingError):
        await appointments.reschedule(tenant.id, first.id, local(15, 10))

    assert (await Appointment.get(first.id)).starts_at == local(15, 9)
    assert await AppointmentSlot.scoped(tenant.id).count() == 6


async def test_cancel_frees_the_time():
    tenant, contact = await clinic_and_customer()
    appointment = await book(tenant, contact, local(15, 9))

    cancelled = await appointments.cancel(tenant.id, appointment.id)

    assert cancelled.status == "cancelled"
    assert await AppointmentSlot.scoped(tenant.id).count() == 0
    await book(tenant, contact, local(15, 9))


async def test_cancelled_appointments_cannot_be_moved():
    tenant, contact = await clinic_and_customer()
    appointment = await book(tenant, contact, local(15, 9))
    await appointments.cancel(tenant.id, appointment.id)

    with pytest.raises(appointments.SchedulingError):
        await appointments.reschedule(tenant.id, appointment.id, local(15, 10))


async def test_customer_actions_only_reach_their_own_appointments():
    tenant, contact = await clinic_and_customer()
    other = (await customer_writes(tenant, wa_id="573000000000", name="Otro")).contact
    appointment = await book(tenant, other, local(15, 9))

    with pytest.raises(NotFound):
        await appointments.cancel(tenant.id, appointment.id, contact_id=contact.id)


async def test_upcoming_and_attended_for_a_contact(monkeypatch):
    tenant, contact = await clinic_and_customer()
    past = await book(tenant, contact, local(14, 9))
    future = await book(tenant, contact, local(19, 9))
    freeze(monkeypatch, local(16, 12))

    upcoming = await appointments.upcoming_for_contact(tenant.id, contact.id)

    assert [a.id for a in upcoming] == [future.id]
    assert await appointments.attended_count(tenant.id, contact.id) == 1
    assert past.id != future.id

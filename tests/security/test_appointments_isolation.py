import pytest

from app.core.errors import NotFound
from app.modules.appointments import service as appointments
from tests.factories import customer_writes
from tests.scheduling import freeze, local, make_clinic

pytestmark = pytest.mark.usefixtures("database")


@pytest.fixture(autouse=True)
def now(monkeypatch):
    freeze(monkeypatch)


async def two_businesses():
    clinic, _ = await make_clinic("Clínica", "laura@example.com")
    salon, _ = await make_clinic("Peluquería", "sofia@example.com")
    clinic_contact = (await customer_writes(clinic)).contact
    salon_contact = (await customer_writes(salon)).contact
    return clinic, clinic_contact, salon, salon_contact


async def test_the_same_time_can_be_booked_in_two_businesses():
    clinic, clinic_contact, salon, salon_contact = await two_businesses()

    for company, contact in ((clinic, clinic_contact), (salon, salon_contact)):
        await appointments.book(
            company.id,
            contact_id=contact.id,
            service_id="cleaning",
            starts_at=local(15, 9),
            created_by="staff",
        )


async def test_cannot_book_with_another_business_contact():
    clinic, _, _, salon_contact = await two_businesses()

    with pytest.raises(NotFound):
        await appointments.book(
            clinic.id,
            contact_id=salon_contact.id,
            service_id="cleaning",
            starts_at=local(15, 9),
            created_by="staff",
        )


async def test_cannot_move_or_cancel_another_business_appointment():
    clinic, _, salon, salon_contact = await two_businesses()
    appointment = await appointments.book(
        salon.id,
        contact_id=salon_contact.id,
        service_id="cleaning",
        starts_at=local(15, 9),
        created_by="staff",
    )

    with pytest.raises(NotFound):
        await appointments.reschedule(clinic.id, appointment.id, local(15, 10))
    with pytest.raises(NotFound):
        await appointments.cancel(clinic.id, appointment.id)


async def test_availability_ignores_other_business_bookings():
    from datetime import date

    clinic, _, salon, salon_contact = await two_businesses()
    await appointments.book(
        salon.id,
        contact_id=salon_contact.id,
        service_id="cleaning",
        starts_at=local(15, 9),
        created_by="staff",
    )

    starts = await appointments.available_starts(clinic, "cleaning", date(2026, 12, 15))

    assert local(15, 9) in starts

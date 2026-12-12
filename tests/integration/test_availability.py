from datetime import date

import pytest

from app.modules.appointments import service as appointments
from tests.factories import customer_writes
from tests.scheduling import freeze, local, make_clinic

pytestmark = pytest.mark.usefixtures("database")


@pytest.fixture(autouse=True)
def now(monkeypatch):
    freeze(monkeypatch)


def hhmm(starts) -> list[str]:
    return [f"{(s.hour - 5) % 24:02d}:{s.minute:02d}" for s in starts]


async def test_free_times_follow_opening_hours_and_duration():
    company, _ = await make_clinic()

    starts = await appointments.available_starts(company, "cleaning", date(2026, 12, 15))

    times = hhmm(starts)
    assert times[0] == "08:00"
    assert times[-1] == "11:15"  # 11:15 + 40 min ends before 12:00
    assert "11:30" not in times
    assert len(times) == 14


async def test_split_days_offer_both_blocks():
    company, _ = await make_clinic()

    times = hhmm(await appointments.available_starts(company, "checkup", date(2026, 12, 21)))

    assert "11:30" in times and "14:00" in times and "17:30" in times
    assert "12:00" not in times and "13:45" not in times


async def test_closed_days_have_no_times():
    company, _ = await make_clinic()

    assert await appointments.available_starts(company, "cleaning", date(2026, 12, 20)) == []


async def test_booked_time_is_not_offered():
    company, _ = await make_clinic()
    incoming = await customer_writes(company)
    await appointments.book(
        company.id,
        contact_id=incoming.contact.id,
        service_id="cleaning",
        starts_at=local(15, 9),
        created_by="staff",
    )

    times = hhmm(await appointments.available_starts(company, "cleaning", date(2026, 12, 15)))

    assert "08:15" in times  # ends 08:55
    assert not {"08:30", "08:45", "09:00", "09:15", "09:30"} & set(times)
    assert "09:45" in times


async def test_minimum_notice_hides_times_too_soon():
    company, _ = await make_clinic()  # now is 07:00 on Monday 14; one hour of notice

    times = hhmm(await appointments.available_starts(company, "cleaning", date(2026, 12, 14)))

    assert times[0] == "08:00"
    company.booking.min_notice_minutes = 120
    times = hhmm(await appointments.available_starts(company, "cleaning", date(2026, 12, 14)))
    assert times[0] == "09:00"


async def test_days_beyond_the_booking_window_have_no_times():
    company, _ = await make_clinic()
    company.booking.max_days_ahead = 7

    assert await appointments.available_starts(company, "cleaning", date(2026, 12, 26)) == []


async def test_unknown_service_is_rejected():
    company, _ = await make_clinic()

    with pytest.raises(appointments.SchedulingError):
        await appointments.available_starts(company, "whitening", date(2026, 12, 15))

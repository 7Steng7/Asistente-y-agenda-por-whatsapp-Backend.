import pytest
from httpx import AsyncClient

from app.modules.appointments import service as appointments
from tests.conftest import ORIGIN
from tests.factories import PASSWORD, customer_writes
from tests.scheduling import freeze, local, make_clinic

pytestmark = pytest.mark.usefixtures("database")


@pytest.fixture(autouse=True)
def now(monkeypatch):
    freeze(monkeypatch)


async def login(client: AsyncClient):
    company, _ = await make_clinic()
    incoming = await customer_writes(company)
    await client.post(
        "/api/v1/auth/login",
        json={"email": "laura@example.com", "password": PASSWORD},
        headers={"Origin": ORIGIN},
    )
    return company, incoming


async def test_availability(client: AsyncClient):
    await login(client)

    response = await client.get(
        "/api/v1/availability", params={"service_id": "cleaning", "date": "2026-12-15"}
    )

    assert response.status_code == 200
    starts = response.json()["starts"]
    assert starts[0] == "2026-12-15T13:00:00Z"
    assert len(starts) == 14


async def test_unknown_service_is_409(client: AsyncClient):
    await login(client)

    response = await client.get(
        "/api/v1/availability", params={"service_id": "nope", "date": "2026-12-15"}
    )

    assert response.status_code == 409


async def test_book_list_move_and_cancel(client: AsyncClient):
    _, incoming = await login(client)

    created = await client.post(
        "/api/v1/appointments",
        json={
            "contact_id": str(incoming.contact.id),
            "service_id": "cleaning",
            "starts_at": "2026-12-15T14:00:00Z",
        },
    )
    assert created.status_code == 201
    appointment = created.json()
    assert appointment["service_name"] == "Limpieza"
    assert appointment["created_by"] == "staff"
    assert appointment["created_by_name"]  # the person who booked it

    taken = await client.post(
        "/api/v1/appointments",
        json={
            "contact_id": str(incoming.contact.id),
            "service_id": "checkup",
            "starts_at": "2026-12-15T14:15:00Z",
        },
    )
    assert taken.status_code == 409
    assert "disponible" in taken.json()["detail"]

    listed = await client.get(
        "/api/v1/appointments",
        params={"from": "2026-12-14T00:00:00Z", "to": "2026-12-21T00:00:00Z"},
    )
    assert [a["id"] for a in listed.json()] == [appointment["id"]]

    moved = await client.patch(
        f"/api/v1/appointments/{appointment['id']}", json={"starts_at": "2026-12-15T15:00:00Z"}
    )
    assert moved.status_code == 200
    assert moved.json()["status"] == "rescheduled"

    assert (await client.delete(f"/api/v1/appointments/{appointment['id']}")).status_code == 204
    listed = await client.get(
        "/api/v1/appointments",
        params={"from": "2026-12-14T00:00:00Z", "to": "2026-12-21T00:00:00Z"},
    )
    assert listed.json()[0]["status"] == "cancelled"


async def test_range_is_limited(client: AsyncClient):
    await login(client)

    response = await client.get(
        "/api/v1/appointments",
        params={"from": "2026-01-01T00:00:00Z", "to": "2026-12-31T00:00:00Z"},
    )

    assert response.status_code == 400


async def test_customer_profile_shows_next_and_attended_appointments(client, monkeypatch):
    company, incoming = await login(client)
    for day in (14, 19):
        await appointments.book(
            company.id,
            contact_id=incoming.contact.id,
            service_id="cleaning",
            starts_at=local(day, 9),
            created_by="staff",
        )
    freeze(monkeypatch, local(16, 12))

    detail = (await client.get(f"/api/v1/conversations/{incoming.conversation.id}")).json()

    assert detail["profile"]["next_appointment"] == {
        "service": "Limpieza",
        "starts_at": "2026-12-19T14:00:00Z",
    }
    assert detail["profile"]["attended_appointment_count"] == 1

import pytest

from app.modules.companies.models import Company
from tests.factories import PASSWORD, RECEPTION_PASSWORD, make_company_with_owner, make_reception
from tests.panel import logged_in

pytestmark = pytest.mark.usefixtures("database")

OWNER = ("laura@example.com", PASSWORD)
RECEPTION = ("camila@example.com", RECEPTION_PASSWORD)


@pytest.fixture
async def clinic():
    company, _ = await make_company_with_owner(phone_number_id="1111")
    await make_reception(company)
    return company


async def test_both_roles_can_read_the_settings(clinic):
    for who in (OWNER, RECEPTION):
        async with logged_in(*who) as http:
            settings = (await http.get("/api/v1/company")).json()
        assert settings["name"] == "Clínica Dental Ejemplo"
        assert settings["timezone"] == "America/Bogota"
        assert settings["whatsapp_connected"] is True
        assert "whatsapp_phone_number_id" not in settings
        assert settings["booking"] == {"min_notice_minutes": 60, "max_days_ahead": 60}


async def test_owner_updates_the_settings(clinic):
    async with logged_in(*OWNER) as http:
        response = await http.patch(
            "/api/v1/company",
            json={
                "about": "Consultorio en Chapinero.",
                "faqs": [{"question": "¿Aceptan tarjeta?", "answer": "Sí."}],
                "services": [{"name": "Limpieza", "duration_minutes": 40, "price": 120000}],
                "opening_hours": {"monday": [{"start": "08:00", "end": "12:00"}]},
                "booking": {"min_notice_minutes": 120, "max_days_ahead": 30},
            },
        )
        assert response.status_code == 200, response.text
        service_id = response.json()["services"][0]["id"]

        renamed = await http.patch(
            "/api/v1/company",
            json={
                "services": [{"id": service_id, "name": "Limpieza dental", "duration_minutes": 45}]
            },
        )

    settings = renamed.json()
    assert settings["services"][0]["id"] == service_id  # existing ids are kept
    assert settings["about"] == "Consultorio en Chapinero."  # untouched fields stay
    stored = await Company.get(clinic.id)
    assert stored.services[0].name == "Limpieza dental"
    assert stored.opening_hours["monday"][0].start == "08:00"
    assert stored.booking.min_notice_minutes == 120


async def test_reception_cannot_change_the_settings(clinic):
    async with logged_in(*RECEPTION) as http:
        response = await http.patch("/api/v1/company", json={"about": "otro"})

    assert response.status_code == 403


@pytest.mark.parametrize(
    "body",
    [
        {"timezone": "Mars/Olympus"},
        {"opening_hours": {"monday": [{"start": "08:10", "end": "12:00"}]}},
        {"opening_hours": {"monday": [{"start": "12:00", "end": "08:00"}]}},
        {"opening_hours": {"funday": [{"start": "08:00", "end": "12:00"}]}},
        {
            "opening_hours": {
                "monday": [{"start": "08:00", "end": "12:00"}, {"start": "11:00", "end": "13:00"}]
            }
        },
        {"services": [{"name": "A", "duration_minutes": 0}]},
        {
            "services": [
                {"id": "x", "name": "A", "duration_minutes": 30},
                {"id": "x", "name": "B", "duration_minutes": 30},
            ]
        },
        {"faqs": [{"question": "q", "answer": "a"}] * 101},
        {"whatsapp_phone_number_id": "2222"},
        {"retention_days": 3},
        {"name": ""},
    ],
)
async def test_invalid_settings_are_rejected(clinic, body):
    async with logged_in(*OWNER) as http:
        response = await http.patch("/api/v1/company", json=body)

    assert response.status_code == 422
    assert (await Company.get(clinic.id)).whatsapp_phone_number_id == "1111"

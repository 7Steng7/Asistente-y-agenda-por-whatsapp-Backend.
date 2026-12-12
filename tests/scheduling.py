"""A business with services and opening hours, and a fixed 'now' for the tests."""

from datetime import UTC, datetime

from app.core import clock
from app.modules.tenants.models import Tenant
from tests.factories import make_tenant_with_owner

# Monday 2026-12-14, 07:00 in Bogotá (UTC-5).
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)

HOURS = {
    "monday": [{"start": "08:00", "end": "12:00"}, {"start": "14:00", "end": "18:00"}],
    "tuesday": [{"start": "08:00", "end": "12:00"}],
    "saturday": [{"start": "08:00", "end": "12:00"}],
}
SERVICES = [
    {"id": "cleaning", "name": "Limpieza", "duration_minutes": 40, "price": 120000},
    {"id": "checkup", "name": "Valoración", "duration_minutes": 30},
]


def freeze(monkeypatch, now: datetime = NOW) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: now)


async def make_clinic(business="Clínica Dental Ejemplo", email="laura@example.com"):
    tenant, owner = await make_tenant_with_owner(business, email)
    tenant = Tenant.model_validate(
        {
            **tenant.model_dump(by_alias=True),
            "timezone": "America/Bogota",
            "opening_hours": HOURS,
            "services": SERVICES,
        }
    )
    await tenant.save()
    return tenant, owner


def local(day: int, hour: int, minute: int = 0) -> datetime:
    """A time in December 2026 in Bogotá, as UTC."""
    return datetime(2026, 12, day, hour + 5, minute, tzinfo=UTC)

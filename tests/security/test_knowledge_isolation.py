import asyncio

import httpx
import pytest

from app.core.errors import NotFound
from app.modules.knowledge import service as knowledge
from app.modules.knowledge import voyage
from app.workers import jobs as worker_jobs
from tests.factories import as_current, make_company_with_owner
from tests.fake_voyage import FakeVoyage

pytestmark = pytest.mark.usefixtures("database")


@pytest.fixture(autouse=True)
def voyage_api(monkeypatch):
    fake = FakeVoyage()
    monkeypatch.setattr(voyage, "_transport", httpx.MockTransport(fake.handler))


async def test_search_never_returns_another_business_chunks():
    clinic, clinic_owner = await make_company_with_owner("Clínica", "laura@example.com")
    salon, salon_owner = await make_company_with_owner("Peluquería", "sofia@example.com")
    entry = await knowledge.create_entry(
        as_current(salon_owner), "Precios", "Corte de cabello: $40.000"
    )
    await worker_jobs.index_knowledge({}, company_id=str(salon.id), entry_id=str(entry.id))
    other = await knowledge.create_entry(as_current(clinic_owner), "Horario", "Abrimos a las 8")
    await worker_jobs.index_knowledge({}, company_id=str(clinic.id), entry_id=str(other.id))

    for _ in range(50):  # wait until the index sees both businesses
        if (await knowledge.search(salon.id, "precio corte cabello")).chunks:
            break
        await asyncio.sleep(0.2)
    hits = await knowledge.search(clinic.id, "precio corte cabello")

    assert all(chunk.title != "Precios" for chunk in hits.chunks)


async def test_cannot_delete_another_business_entry():
    _, clinic_owner = await make_company_with_owner("Clínica", "laura@example.com")
    _, salon_owner = await make_company_with_owner("Peluquería", "sofia@example.com")
    entry = await knowledge.create_entry(as_current(salon_owner), "Precios", "Corte: $40.000")

    with pytest.raises(NotFound):
        await knowledge.delete_entry(as_current(clinic_owner), entry.id)

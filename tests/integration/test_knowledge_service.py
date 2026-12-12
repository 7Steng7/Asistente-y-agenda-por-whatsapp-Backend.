import asyncio

import httpx
import pytest

from app.modules.knowledge import service as knowledge
from app.modules.knowledge import voyage
from app.modules.knowledge.models import KnowledgeChunk, KnowledgeEntry
from app.workers import jobs as worker_jobs
from tests.factories import as_current, make_company_with_owner, make_reception
from tests.fake_voyage import FakeVoyage

pytestmark = pytest.mark.usefixtures("database")

POLICY = (
    "Cancelaciones: puedes cancelar o mover tu cita hasta 24 horas antes sin costo.\n\n"
    "Si no asistes sin avisar, la siguiente cita requiere un anticipo de $30.000."
)
PARKING = "Parqueadero: hay parqueadero gratuito para pacientes en el sótano del edificio."


@pytest.fixture
def voyage_api(monkeypatch) -> FakeVoyage:
    fake = FakeVoyage()
    monkeypatch.setattr(voyage, "_transport", httpx.MockTransport(fake.handler))
    return fake


async def add_and_index(owner, title, content):
    entry = await knowledge.create_entry(as_current(owner), title, content)
    await worker_jobs.index_knowledge({}, company_id=str(entry.company_id), entry_id=str(entry.id))
    return await KnowledgeEntry.get(entry.id)


async def search_until_found(company_id, query, expected=1):
    """Atlas updates the vector index a moment after the write."""
    for _ in range(100):
        hits = await knowledge.search(company_id, query)
        if len(hits.chunks) >= expected:
            return hits
        await asyncio.sleep(0.2)
    return hits


async def test_new_entries_wait_for_the_worker(jobs):
    company, owner = await make_company_with_owner()

    entry = await knowledge.create_entry(as_current(owner), "Cancelaciones", POLICY)

    assert entry.status == "pending"
    assert jobs.named("index_knowledge") == [
        {"company_id": str(company.id), "entry_id": str(entry.id)}
    ]


async def test_reception_can_add_entries_too():
    company, _ = await make_company_with_owner()
    reception = await make_reception(company)

    entry = await knowledge.create_entry(as_current(reception), "Parqueadero", PARKING)

    assert entry.created_by == reception.name


async def test_worker_stores_chunks_with_document_embeddings(voyage_api):
    company, owner = await make_company_with_owner()

    entry = await add_and_index(owner, "Cancelaciones", POLICY)

    assert entry.status == "ready"
    assert entry.chunk_count == 1
    assert entry.embedding_tokens > 0
    [chunk] = await KnowledgeChunk.scoped(company.id).to_list()
    assert chunk.title == "Cancelaciones"
    assert len(chunk.embedding) == 1024
    [request] = voyage_api.requests
    assert request["body"]["model"] == "voyage-4-lite"
    assert request["body"]["input_type"] == "document"
    assert request["body"]["input"] == ["Cancelaciones\n\n" + POLICY]
    assert request["auth"] == "Bearer test-voyage-key"


async def test_search_finds_the_closest_chunk(voyage_api):
    company, owner = await make_company_with_owner()
    await add_and_index(owner, "Cancelaciones", POLICY)
    await add_and_index(owner, "Parqueadero", PARKING)

    hits = await search_until_found(company.id, "¿Tienen parqueadero para pacientes?", expected=2)

    assert hits.chunks[0].title == "Parqueadero"
    assert voyage_api.requests[-1]["body"]["input_type"] == "query"
    assert hits.tokens > 0


async def test_rejected_by_voyage_marks_the_entry_failed(voyage_api):
    _, owner = await make_company_with_owner()
    voyage_api.status = 400

    entry = await add_and_index(owner, "Cancelaciones", POLICY)

    assert entry.status == "failed"


async def test_voyage_outage_is_retried_and_then_marked_failed(voyage_api):
    _, owner = await make_company_with_owner()
    voyage_api.status = 503
    entry = await knowledge.create_entry(as_current(owner), "Cancelaciones", POLICY)
    args = {"company_id": str(entry.company_id), "entry_id": str(entry.id)}

    with pytest.raises(voyage.TemporaryError):
        await worker_jobs.index_knowledge({}, **args)
    assert (await KnowledgeEntry.get(entry.id)).status == "pending"

    class LastAttempt:
        attempts, retries = 4, 3

    await worker_jobs.index_knowledge({"job": LastAttempt()}, **args)
    assert (await KnowledgeEntry.get(entry.id)).status == "failed"


async def test_deleting_an_entry_removes_its_chunks(voyage_api):
    company, owner = await make_company_with_owner()
    entry = await add_and_index(owner, "Cancelaciones", POLICY)

    await knowledge.delete_entry(as_current(owner), entry.id)

    assert await KnowledgeEntry.get(entry.id) is None
    assert await KnowledgeChunk.scoped(company.id).count() == 0


async def test_an_entry_deleted_before_indexing_is_skipped(voyage_api):
    _, owner = await make_company_with_owner()
    entry = await knowledge.create_entry(as_current(owner), "Cancelaciones", POLICY)
    await knowledge.delete_entry(as_current(owner), entry.id)

    await worker_jobs.index_knowledge({}, company_id=str(entry.company_id), entry_id=str(entry.id))

    assert voyage_api.requests == []


async def test_has_ready_entries_only_after_indexing(voyage_api):
    company, owner = await make_company_with_owner()
    entry = await knowledge.create_entry(as_current(owner), "Cancelaciones", POLICY)
    assert await knowledge.has_ready_entries(company.id) is False

    await worker_jobs.index_knowledge({}, company_id=str(company.id), entry_id=str(entry.id))

    assert await knowledge.has_ready_entries(company.id) is True


async def test_search_returns_nothing_while_the_index_is_being_built(voyage_api, monkeypatch):
    from pymongo.errors import OperationFailure

    company, _ = await make_company_with_owner()

    async def building(*args, **kwargs):
        raise OperationFailure("cannot query vector index while in state INITIAL_SYNC", 8)

    collection = KnowledgeChunk.get_pymongo_collection()
    monkeypatch.setattr(type(collection), "aggregate", building)

    hits = await knowledge.search(company.id, "parqueadero")

    assert hits.chunks == []

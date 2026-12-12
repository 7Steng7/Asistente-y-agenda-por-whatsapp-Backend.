from datetime import UTC, datetime

import httpx
import pytest

from app.core import clock
from app.modules.assistant import llm
from app.modules.assistant import service as assistant
from app.modules.companies.models import Company
from app.modules.conversations import service as conversations
from app.modules.conversations.models import Contact
from app.modules.knowledge import service as knowledge
from app.modules.knowledge import voyage
from app.modules.usage import service as usage
from app.modules.usage.models import UsageMonth
from app.workers import jobs as worker_jobs
from tests.factories import (
    PASSWORD,
    RECEPTION_PASSWORD,
    as_current,
    customer_writes,
    make_company_with_owner,
    make_reception,
)
from tests.fake_claude import FakeClaude, says
from tests.fake_voyage import FakeVoyage
from tests.panel import logged_in

pytestmark = pytest.mark.usefixtures("database")


@pytest.fixture
def claude(monkeypatch) -> FakeClaude:
    fake = FakeClaude()
    monkeypatch.setattr(llm, "create", fake.create)
    return fake


async def business(budget=1.0):
    company, owner = await make_company_with_owner()
    await company.set({Company.ai_monthly_budget_usd: budget})
    return company, owner


async def test_spend_is_added_up_per_business_and_month(monkeypatch):
    company, _ = await business()
    # 03:00 UTC on January 1st is still December 31st in Bogotá.
    monkeypatch.setattr(clock, "utcnow", lambda: datetime(2027, 1, 1, 3, 0, tzinfo=UTC))

    await usage.record_claude(company.id, "claude-haiku-5-5", 1000, 100, 0)
    await usage.record_claude(company.id, "claude-haiku-5-5", 1000, 100, 0)
    await usage.record_embeddings(company.id, 5000)

    [month] = await UsageMonth.scoped(company.id).to_list()
    assert month.month == "2026-12"
    assert month.claude_input_tokens == 2000
    assert month.claude_output_tokens == 200
    assert month.embedding_tokens == 5000
    assert month.cost_usd == pytest.approx(0.0003 + 0.0001)


async def test_alerts_once_at_80_and_once_at_100_percent(events):
    company, _ = await business(budget=0.001)

    for _ in range(9):  # 0.00015 each with Haiku
        await usage.record_claude(company.id, "claude-haiku-5-5", 1000, 100, 0)

    kinds = [e["type"] for e in events if e["type"].startswith("usage.")]
    assert kinds == ["usage.warning", "usage.limit_reached"]
    assert await usage.is_exhausted(company.id)


async def test_assistant_records_what_each_call_costs(claude):
    company, _ = await business()
    incoming = await customer_writes(company)
    await incoming.contact.set({Contact.privacy_notice_sent_at: incoming.message.created_at})
    claude.will(says("Hola"))

    await assistant.reply(company.id, incoming.conversation.id)

    [month] = await UsageMonth.scoped(company.id).to_list()
    assert month.claude_input_tokens == 1000
    assert month.replies == 1
    assert month.cost_usd == pytest.approx(0.00015)


async def test_over_the_budget_a_person_answers_instead(claude):
    company, _ = await business(budget=0.0001)
    await usage.record_claude(company.id, "claude-haiku-5-5", 1000, 100, 0)
    incoming = await customer_writes(company)
    await incoming.contact.set({Contact.privacy_notice_sent_at: incoming.message.created_at})

    await assistant.reply(company.id, incoming.conversation.id)

    assert claude.requests == []
    conversation = await conversations.get_conversation(company.id, incoming.conversation.id)
    assert conversation.status == "human"
    messages = await conversations.recent_messages(company.id, conversation.id)
    assert any(m.author == "assistant" and "persona" in m.content for m in messages)


async def test_knowledge_embeddings_are_recorded(monkeypatch):
    company, owner = await business()
    fake = FakeVoyage()
    monkeypatch.setattr(voyage, "_transport", httpx.MockTransport(fake.handler))
    entry = await knowledge.create_entry(as_current(owner), "Parqueadero", "Hay parqueadero gratis")

    await worker_jobs.index_knowledge({}, company_id=str(company.id), entry_id=str(entry.id))
    await knowledge.search(company.id, "parqueadero")

    [month] = await UsageMonth.scoped(company.id).to_list()
    assert month.embedding_tokens > 0


async def test_owner_sees_the_month_and_reception_does_not():
    company, _ = await business(budget=1.0)
    await make_reception(company)
    await usage.record_claude(company.id, "claude-haiku-5-5", 1_000_000, 0, 0)  # $0.10

    async with logged_in("laura@example.com", PASSWORD) as http:
        body = (await http.get("/api/v1/usage")).json()
    async with logged_in("camila@example.com", RECEPTION_PASSWORD) as http:
        assert (await http.get("/api/v1/usage")).status_code == 403

    assert body["current"]["cost_usd"] == pytest.approx(0.1)
    assert body["current"]["budget_usd"] == 1.0
    assert body["current"]["percent"] == 10
    assert body["current"]["status"] == "ok"
    assert len(body["history"]) == 1


async def test_spend_of_one_business_does_not_count_for_another():
    company, _ = await business(budget=0.0001)
    other, _ = await make_company_with_owner("Peluquería", "sofia@example.com")

    await usage.record_claude(company.id, "claude-haiku-5-5", 1000, 100, 0)

    assert await usage.is_exhausted(company.id)
    assert not await usage.is_exhausted(other.id)

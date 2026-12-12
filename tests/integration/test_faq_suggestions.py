import pytest

from app.modules.assistant import llm
from app.modules.assistant import service as assistant
from app.modules.conversations.models import Contact
from app.modules.tenants.models import Tenant
from tests.factories import (
    RECEPTION_PASSWORD,
    customer_writes,
    make_reception,
    make_tenant_with_owner,
)
from tests.fake_claude import FakeClaude, calls, says
from tests.panel import logged_in

pytestmark = pytest.mark.usefixtures("database")


async def unanswered_question(monkeypatch, tenant, question: str):
    fake = FakeClaude()
    monkeypatch.setattr(llm, "create", fake.create)
    incoming = await customer_writes(tenant, question)
    await incoming.contact.set({Contact.privacy_notice_sent_at: incoming.message.created_at})
    fake.will(
        calls("hand_over_to_person", reason="no_information"),
        says("Te comunico con una persona."),
    )
    await assistant.reply(tenant.id, incoming.conversation.id)


async def test_reception_turns_an_unanswered_question_into_a_faq(monkeypatch):
    tenant, _ = await make_tenant_with_owner()
    await make_reception(tenant)
    await unanswered_question(monkeypatch, tenant, "¿Atienden a niños?")

    async with logged_in("camila@example.com", RECEPTION_PASSWORD) as http:
        [suggestion] = (await http.get("/api/v1/tenant/faq-suggestions")).json()
        assert suggestion["question"] == "¿Atienden a niños?"

        added = await http.post(
            "/api/v1/tenant/faqs",
            json={
                "question": "¿Atienden a niños?",
                "answer": "Sí, desde los 3 años.",
                "suggestion_id": suggestion["id"],
            },
        )
        assert added.status_code == 201
        assert (await http.get("/api/v1/tenant/faq-suggestions")).json() == []

    stored = await Tenant.get(tenant.id)
    assert stored.faqs[-1].answer == "Sí, desde los 3 años."

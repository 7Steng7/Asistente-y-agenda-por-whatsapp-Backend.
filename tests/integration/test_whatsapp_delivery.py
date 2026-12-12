import json

import httpx
import pytest

from app.modules.conversations import service as conversations
from app.modules.conversations.models import Message
from app.modules.whatsapp import client as whatsapp_client
from app.workers import jobs as worker_jobs
from tests.factories import customer_writes, make_company_with_owner

pytestmark = pytest.mark.usefixtures("database")


@pytest.fixture
def meta(monkeypatch):
    """Fake Graph API. Set `meta.status` to make it fail."""

    class FakeMeta:
        def __init__(self) -> None:
            self.status = 200
            self.requests: list[httpx.Request] = []

        def handler(self, request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            if self.status != 200:
                return httpx.Response(self.status, json={"error": {"message": "nope"}})
            return httpx.Response(200, json={"messages": [{"id": "wamid.out.99"}]})

    fake = FakeMeta()
    monkeypatch.setattr(whatsapp_client, "_transport", httpx.MockTransport(fake.handler))
    return fake


async def pending_reply(phone_number_id="1111", channel="whatsapp"):
    company, _ = await make_company_with_owner(phone_number_id=phone_number_id)
    incoming = await customer_writes(company, channel=channel)
    reply = await conversations.add_assistant_message(
        company.id, incoming.conversation.id, "¡Hola Andrea!"
    )
    return company, reply


async def test_delivers_through_the_graph_api_and_stores_the_whatsapp_id(meta):
    company, reply = await pending_reply()

    await worker_jobs.deliver_message({}, company_id=str(company.id), message_id=str(reply.id))

    request = meta.requests[0]
    assert request.url.path.endswith("/1111/messages")
    assert request.headers["authorization"] == "Bearer test-access-token"
    assert json.loads(request.content) == {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": "573102342290",
        "type": "text",
        "text": {"preview_url": False, "body": "¡Hola Andrea!"},
    }
    stored = await Message.get(reply.id)
    assert (stored.delivery_status, stored.wa_message_id) == ("sent", "wamid.out.99")


async def test_rejected_messages_are_marked_failed_without_retrying(meta):
    meta.status = 400
    company, reply = await pending_reply()
    await worker_jobs.deliver_message({}, company_id=str(company.id), message_id=str(reply.id))
    assert (await Message.get(reply.id)).delivery_status == "failed"


async def test_temporary_failures_are_retried(meta):
    meta.status = 503
    company, reply = await pending_reply()
    with pytest.raises(whatsapp_client.TemporaryError):
        await worker_jobs.deliver_message({}, company_id=str(company.id), message_id=str(reply.id))
    assert (await Message.get(reply.id)).delivery_status == "pending"


async def test_simulator_messages_are_not_sent_to_meta(meta):
    company, reply = await pending_reply(channel="simulator")
    await worker_jobs.deliver_message({}, company_id=str(company.id), message_id=str(reply.id))
    assert meta.requests == []
    assert (await Message.get(reply.id)).delivery_status == "delivered"

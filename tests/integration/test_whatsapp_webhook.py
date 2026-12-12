from httpx import AsyncClient

from app.modules.conversations import service as conversations
from app.modules.conversations.models import Conversation, Message
from tests.factories import customer_writes, make_company_with_owner
from tests.whatsapp_payloads import button_reply, other_message, signed, status_update, text_message

WEBHOOK = "/api/v1/webhooks/whatsapp"
PHONE_ID = "1111"


async def post(client: AsyncClient, payload: dict, **kwargs):
    body, headers = signed(payload, **kwargs)
    return await client.post(WEBHOOK, content=body, headers={**headers, "Origin": ""})


async def test_meta_verification_handshake(client: AsyncClient):
    params = {
        "hub.mode": "subscribe",
        "hub.verify_token": "test-verify-token",
        "hub.challenge": "12345",
    }
    response = await client.get(WEBHOOK, params=params)
    assert (response.status_code, response.text) == (200, "12345")
    bad = await client.get(WEBHOOK, params={**params, "hub.verify_token": "wrong"})
    assert bad.status_code == 403


async def test_text_messages_are_stored_and_answered_by_the_assistant(client: AsyncClient, jobs):
    company, _ = await make_company_with_owner(phone_number_id=PHONE_ID)

    response = await post(client, text_message(PHONE_ID, "¿Cuánto cuesta una limpieza?"))

    assert response.status_code == 200
    conversation = await Conversation.find_one(Conversation.company_id == company.id)
    assert conversation.contact.name == "Andrea Gómez"
    assert conversation.last_message.content == "¿Cuánto cuesta una limpieza?"
    assert jobs.named("reply_to_customer") == [
        {"company_id": str(company.id), "conversation_id": str(conversation.id)}
    ]


async def test_repeated_deliveries_are_ignored(client: AsyncClient, jobs):
    await make_company_with_owner(phone_number_id=PHONE_ID)
    for _ in range(3):
        assert (await post(client, text_message(PHONE_ID, "Hola"))).status_code == 200
    assert await Message.count() == 1
    assert len(jobs.named("reply_to_customer")) == 1


async def test_invalid_or_missing_signatures_are_rejected(client: AsyncClient):
    await make_company_with_owner(phone_number_id=PHONE_ID)
    assert (
        await post(client, text_message(PHONE_ID, "Hola"), secret="wrong-secret")
    ).status_code == 401
    body, _ = signed(text_message(PHONE_ID, "Hola"))
    unsigned = await client.post(
        WEBHOOK, content=body, headers={"Content-Type": "application/json"}
    )
    assert unsigned.status_code == 401
    assert await Message.count() == 0


async def test_unknown_numbers_are_acknowledged_and_ignored(client: AsyncClient):
    await make_company_with_owner(phone_number_id=PHONE_ID)
    assert (await post(client, text_message("9999", "Hola"))).status_code == 200
    assert await Message.count() == 0


async def test_messages_reach_only_the_business_that_owns_the_number(client: AsyncClient):
    clinic, _ = await make_company_with_owner(phone_number_id=PHONE_ID)
    vet, _ = await make_company_with_owner(
        business="Veterinaria Dos", email="vet@example.com", phone_number_id="2222"
    )
    await post(client, text_message("2222", "Mi perro"))
    assert await Message.find(Message.company_id == clinic.id).count() == 0
    assert await Message.find(Message.company_id == vet.id).count() == 1


async def test_no_assistant_reply_while_a_person_handles_the_conversation(
    client: AsyncClient, jobs
):
    company, _ = await make_company_with_owner(phone_number_id=PHONE_ID)
    first = await customer_writes(company)
    await conversations.hand_over_to_person(company.id, first.conversation.id, "queja")
    await post(client, text_message(PHONE_ID, "¿Hola?", wamid="wamid.later"))
    assert jobs.named("reply_to_customer") == []


async def test_non_text_messages_are_stored_with_a_description(client: AsyncClient):
    await make_company_with_owner(phone_number_id=PHONE_ID)
    await post(client, other_message(PHONE_ID, "audio"))
    await post(client, button_reply(PHONE_ID, "9:00"))
    contents = [m.content for m in await Message.find_all().sort(+Message.created_at).to_list()]
    assert contents == ["[El cliente envió un audio]", "9:00"]


async def test_delivery_statuses_update_outgoing_messages(client: AsyncClient):
    company, _ = await make_company_with_owner(phone_number_id=PHONE_ID)
    incoming = await customer_writes(company)
    reply = await conversations.add_assistant_message(company.id, incoming.conversation.id, "Hola")
    await conversations.mark_sent(company.id, reply.id, "wamid.out.1")

    await post(client, status_update(PHONE_ID, "wamid.out.1", "read"))

    assert (await Message.get(reply.id)).delivery_status == "read"

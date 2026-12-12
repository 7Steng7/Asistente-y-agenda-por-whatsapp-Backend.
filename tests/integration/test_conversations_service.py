from datetime import UTC, datetime, timedelta

import pytest

from app.core.errors import Conflict, NotFound
from app.modules.auth.schemas import CurrentUser
from app.modules.conversations import service
from app.modules.conversations.models import Conversation, Message
from tests.factories import customer_writes, make_reception, make_tenant_with_owner

pytestmark = pytest.mark.usefixtures("database")


def as_current(user) -> CurrentUser:
    from beanie import PydanticObjectId

    return CurrentUser(
        session_id=PydanticObjectId(),
        user_id=user.id,
        tenant_id=user.tenant_id,
        role=user.role,
        name=user.name,
        email=user.email,
    )


async def test_incoming_messages_open_one_conversation_per_contact():
    tenant, _ = await make_tenant_with_owner()
    first = await customer_writes(tenant, "Hola")
    second = await customer_writes(tenant, "¿Atienden sábados?")
    other = await customer_writes(tenant, "Buenas", wa_id="573000004512", name=None)

    assert first.conversation.id == second.conversation.id != other.conversation.id
    conversation = await Conversation.get(first.conversation.id)
    assert conversation.status == "bot"
    assert conversation.last_message.content == "¿Atienden sábados?"
    assert conversation.contact.phone == "+57 310 *** 2290"
    assert conversation.expires_at - conversation.last_message_at == timedelta(days=90)


async def test_duplicate_whatsapp_messages_are_stored_once():
    tenant, _ = await make_tenant_with_owner()
    first = await customer_writes(tenant, "Hola", wa_message_id="wamid.1")
    again = await customer_writes(tenant, "Hola", wa_message_id="wamid.1")
    assert first.is_new and not again.is_new
    assert await Message.find(Message.tenant_id == tenant.id).count() == 1


async def test_a_closed_conversation_is_not_reopened():
    tenant, owner = await make_tenant_with_owner()
    first = await customer_writes(tenant)
    await service.close(as_current(owner), first.conversation.id)
    second = await customer_writes(tenant, "Hola de nuevo")
    assert second.conversation.id != first.conversation.id


async def test_take_over_reply_and_release():
    tenant, owner = await make_tenant_with_owner()
    reception = await make_reception(tenant)
    incoming = await customer_writes(tenant)
    conversation_id = incoming.conversation.id

    with pytest.raises(Conflict):
        await service.send_human_message(as_current(reception), conversation_id, "Hola")

    await service.take_over(as_current(reception), conversation_id)
    message = await service.send_human_message(as_current(reception), conversation_id, " Hola ")
    assert (message.author, message.author_name, message.content) == (
        "human",
        "Camila Rojas",
        "Hola",
    )
    assert message.delivery_status == "pending"

    with pytest.raises(Conflict):
        await service.send_human_message(as_current(owner), conversation_id, "Yo también")

    await service.release(as_current(reception), conversation_id)
    conversation = await Conversation.get(conversation_id)
    assert (conversation.status, conversation.assigned_to) == ("bot", None)
    authors = [
        m.author for m in await Message.find(Message.conversation_id == conversation_id).to_list()
    ]
    assert authors == ["customer", "system", "human", "system"]


async def test_human_replies_are_queued_for_delivery(jobs):
    tenant, owner = await make_tenant_with_owner()
    incoming = await customer_writes(tenant)
    await service.take_over(as_current(owner), incoming.conversation.id)
    message = await service.send_human_message(as_current(owner), incoming.conversation.id, "Hola")
    assert jobs.named("deliver_message") == [
        {"tenant_id": str(tenant.id), "message_id": str(message.id)}
    ]


async def test_whatsapp_only_allows_free_replies_within_24_hours():
    tenant, owner = await make_tenant_with_owner()
    incoming = await customer_writes(tenant)
    await service.take_over(as_current(owner), incoming.conversation.id)
    await Conversation.get_pymongo_collection().update_one(
        {"_id": incoming.conversation.id},
        {"$set": {"last_customer_message_at": datetime.now(UTC) - timedelta(hours=25)}},
    )
    with pytest.raises(Conflict, match="24 horas"):
        await service.send_human_message(as_current(owner), incoming.conversation.id, "Hola")


async def test_simulator_conversations_have_no_24_hour_window():
    tenant, owner = await make_tenant_with_owner()
    incoming = await customer_writes(tenant, channel="simulator")
    await service.take_over(as_current(owner), incoming.conversation.id)
    await Conversation.get_pymongo_collection().update_one(
        {"_id": incoming.conversation.id},
        {"$set": {"last_customer_message_at": datetime.now(UTC) - timedelta(days=3)}},
    )
    await service.send_human_message(as_current(owner), incoming.conversation.id, "Hola")


async def test_hand_over_to_person_leaves_it_unassigned_with_a_reason():
    tenant, _ = await make_tenant_with_owner()
    incoming = await customer_writes(tenant)
    await service.hand_over_to_person(tenant.id, incoming.conversation.id, "pregunta sin respuesta")
    conversation = await Conversation.get(incoming.conversation.id)
    assert (conversation.status, conversation.assigned_to) == ("human", None)
    assert await service.count_needing_person(tenant.id) == 1
    last = (
        await Message.find(Message.conversation_id == conversation.id)
        .sort(-Message.created_at)
        .first_or_none()
    )
    assert last.content == "Traspaso a persona · motivo: pregunta sin respuesta"


async def test_list_filters_searches_and_paginates():
    tenant, _ = await make_tenant_with_owner()
    for index in range(25):
        await customer_writes(
            tenant, f"Mensaje {index}", wa_id=f"57300000{index:04d}", name=f"Cliente {index}"
        )
    andrea = await customer_writes(tenant, "Última", wa_id="573102342290", name="Andrea Gómez")
    await service.hand_over_to_person(tenant.id, andrea.conversation.id, "queja")

    first = await service.list_conversations(tenant.id, limit=20)
    second = await service.list_conversations(tenant.id, limit=20, cursor=first.next_cursor)
    assert len(first.items) == 20 and len(second.items) == 6 and second.next_cursor is None
    assert first.items[0].contact.name == "Andrea Gómez"
    assert len({c.id for c in first.items + second.items}) == 26

    assert [
        c.contact.name for c in (await service.list_conversations(tenant.id, status="human")).items
    ] == ["Andrea Gómez"]
    assert [
        c.contact.name for c in (await service.list_conversations(tenant.id, q="andrea")).items
    ] == ["Andrea Gómez"]
    assert [
        c.contact.name for c in (await service.list_conversations(tenant.id, q="2290")).items
    ] == ["Andrea Gómez"]
    assert (await service.list_conversations(tenant.id, q=".*")).items == []


async def test_detail_includes_the_customer_profile():
    tenant, _ = await make_tenant_with_owner()
    incoming = await customer_writes(tenant)
    detail = await service.get_detail(tenant.id, incoming.conversation.id)
    assert detail.profile.conversation_count == 1
    assert detail.profile.retention_days == 90
    assert detail.profile.next_appointment is None


async def test_messages_are_paginated_newest_first():
    tenant, _ = await make_tenant_with_owner()
    for index in range(25):
        incoming = await customer_writes(tenant, f"Mensaje {index}")
    page = await service.list_messages(tenant.id, incoming.conversation.id, limit=20)
    assert page.items[0].content == "Mensaje 24" and len(page.items) == 20
    rest = await service.list_messages(tenant.id, incoming.conversation.id, cursor=page.next_cursor)
    assert [m.content for m in rest.items] == [f"Mensaje {i}" for i in range(4, -1, -1)]


async def test_delivery_status_only_moves_forward():
    tenant, owner = await make_tenant_with_owner()
    incoming = await customer_writes(tenant)
    await service.take_over(as_current(owner), incoming.conversation.id)
    message = await service.send_human_message(as_current(owner), incoming.conversation.id, "Hola")
    await service.mark_sent(tenant.id, message.id, "wamid.out")
    await service.update_delivery(tenant.id, "wamid.out", "read")
    await service.update_delivery(tenant.id, "wamid.out", "delivered")  # arrives late
    assert (await Message.get(message.id)).delivery_status == "read"


async def test_unknown_conversations_are_not_found():
    tenant, _ = await make_tenant_with_owner()
    from beanie import PydanticObjectId

    with pytest.raises(NotFound):
        await service.get_detail(tenant.id, PydanticObjectId())

"""Conversations with customers, messages and the handoff between assistant and people."""

import re
from dataclasses import dataclass
from datetime import timedelta

from beanie import PydanticObjectId
from pymongo.errors import DuplicateKeyError

from app.core import events, queue
from app.core.clock import utcnow
from app.core.errors import Conflict, NotFound
from app.core.pagination import DEFAULT_LIMIT, Page, paginate
from app.modules.auth.schemas import CurrentUser
from app.modules.companies.models import Company
from app.modules.conversations.models import (
    Assignee,
    Author,
    Channel,
    Contact,
    ContactRef,
    Conversation,
    ConversationStatus,
    DeliveryStatus,
    LastMessage,
    Message,
    Outcome,
    Proposal,
)
from app.modules.conversations.schemas import (
    ConversationDetailOut,
    ConversationOut,
    CustomerProfile,
    MessageOut,
    NextAppointment,
)

# WhatsApp only allows free-form replies within 24 hours of the customer's last message.
SERVICE_WINDOW = timedelta(hours=24)
_DELIVERY_ORDER = {"pending": 0, "sent": 1, "delivered": 2, "read": 3}


@dataclass(frozen=True)
class IncomingResult:
    conversation: Conversation
    message: Message
    contact: Contact
    is_new: bool


def mask_phone(wa_id: str) -> str:
    digits = re.sub(r"\D", "", wa_id)
    if len(digits) < 8:
        return "***"
    if digits.startswith("57") and len(digits) == 12:
        return f"+57 {digits[2:5]} *** {digits[-4:]}"
    return f"+{digits[:-7]} *** {digits[-4:]}"


async def _retention(company_id: PydanticObjectId) -> timedelta:
    company = await Company.get(company_id)
    return timedelta(days=company.retention_days if company else 90)


async def _get(company_id: PydanticObjectId, conversation_id: PydanticObjectId) -> Conversation:
    conversation = await Conversation.get_scoped(company_id, conversation_id)
    if conversation is None:
        raise NotFound("La conversación no existe.")
    return conversation


async def _add_message(
    conversation: Conversation,
    author: Author,
    content: str,
    **fields: object,
) -> Message:
    now = utcnow()
    retention = await _retention(conversation.company_id)
    message = await Message(
        company_id=conversation.company_id,
        conversation_id=conversation.id,
        author=author,
        content=content,
        created_at=now,
        expires_at=now + retention,
        **fields,
    ).insert()
    changes: dict = {Conversation.expires_at: now + retention}
    if author != "system":
        changes[Conversation.last_message] = LastMessage(content=content, created_at=now)
        changes[Conversation.last_message_at] = now
    if author == "customer":
        changes[Conversation.last_customer_message_at] = now
    await conversation.set(changes)
    await events.publish(
        conversation.company_id,
        {"type": "message.created", "conversation_id": str(conversation.id)},
    )
    return message


async def _set_status(
    conversation: Conversation,
    status: ConversationStatus,
    assignee: Assignee | None,
    note: str,
) -> None:
    await conversation.set({Conversation.status: status, Conversation.assigned_to: assignee})
    await _add_message(conversation, "system", note)
    await events.publish(
        conversation.company_id,
        {"type": "conversation.updated", "conversation_id": str(conversation.id)},
    )


async def _contact(company_id: PydanticObjectId, conversation: Conversation) -> Contact:
    contact = await Contact.get_scoped(company_id, conversation.contact.id)
    if contact is None:
        raise NotFound("El contacto no existe.")
    return contact


# --- Messages from customers -----------------------------------------------------------------


async def _upsert_contact(company_id: PydanticObjectId, wa_id: str, name: str | None) -> Contact:
    contact = await Contact.scoped(company_id, Contact.wa_id == wa_id).first_or_none()
    if contact is None:
        try:
            return await Contact(company_id=company_id, wa_id=wa_id, name=name).insert()
        except DuplicateKeyError:  # the same customer wrote twice at once
            contact = await Contact.scoped(company_id, Contact.wa_id == wa_id).first_or_none()
    if contact is None:
        raise Conflict("No se pudo registrar el contacto.")
    if name and contact.name != name:
        await contact.set({Contact.name: name})
    return contact


async def record_incoming(
    company_id: PydanticObjectId,
    *,
    wa_id: str,
    name: str | None,
    content: str,
    wa_message_id: str | None,
    channel: Channel,
) -> IncomingResult:
    """Stores a customer message. A repeated `wa_message_id` is ignored (`is_new=False`)."""
    if wa_message_id:
        existing = await Message.scoped(
            company_id, Message.wa_message_id == wa_message_id
        ).first_or_none()
        if existing:
            conversation = await _get(company_id, existing.conversation_id)
            contact = await _contact(company_id, conversation)
            return IncomingResult(conversation, existing, contact, is_new=False)

    contact = await _upsert_contact(company_id, wa_id, name)
    conversation = (
        await Conversation.scoped(
            company_id, Conversation.contact.id == contact.id, Conversation.status != "closed"
        )
        .sort(-Conversation.last_message_at)
        .first_or_none()
    )
    if conversation is None:
        now = utcnow()
        conversation = await Conversation(
            company_id=company_id,
            contact=ContactRef(
                id=contact.id, name=contact.name, wa_id=wa_id, phone=mask_phone(wa_id)
            ),
            channel=channel,
            last_message=LastMessage(content=content, created_at=now),
            last_message_at=now,
            expires_at=now + await _retention(company_id),
        ).insert()
    elif name and conversation.contact.name != name:
        await conversation.set({"contact.name": name})

    try:
        message = await _add_message(conversation, "customer", content, wa_message_id=wa_message_id)
    except DuplicateKeyError:  # the same webhook delivered twice at once
        existing = await Message.scoped(
            company_id, Message.wa_message_id == wa_message_id
        ).first_or_none()
        if existing is None:
            raise
        return IncomingResult(conversation, existing, contact, is_new=False)
    return IncomingResult(conversation, message, contact, is_new=True)


# --- Messages from the assistant and the system ----------------------------------------------


async def add_assistant_message(
    company_id: PydanticObjectId,
    conversation_id: PydanticObjectId,
    content: str,
    *,
    source: str | None = None,
    unanswered: bool = False,
    trace: dict | None = None,
) -> Message:
    conversation = await _get(company_id, conversation_id)
    message = await _add_message(
        conversation,
        "assistant",
        content,
        source=source,
        unanswered=unanswered,
        trace=trace,
        delivery_status="pending",
    )
    await queue.enqueue("deliver_message", company_id=str(company_id), message_id=str(message.id))
    return message


async def hand_over_to_person(
    company_id: PydanticObjectId, conversation_id: PydanticObjectId, reason: str
) -> None:
    conversation = await _get(company_id, conversation_id)
    if conversation.status == "human":
        return
    await _set_status(conversation, "human", None, f"Traspaso a persona · motivo: {reason}")


async def add_system_note(
    company_id: PydanticObjectId, conversation_id: PydanticObjectId, content: str
) -> None:
    """A line in the chat for the team, e.g. "Cita agendada". The assistant does not read it."""
    await _add_message(await _get(company_id, conversation_id), "system", content)


async def set_proposal(
    company_id: PydanticObjectId, conversation_id: PydanticObjectId, proposal: Proposal | None
) -> None:
    conversation = await _get(company_id, conversation_id)
    await conversation.set({Conversation.proposal: proposal})


async def set_outcome(
    company_id: PydanticObjectId, conversation_id: PydanticObjectId, outcome: Outcome
) -> None:
    conversation = await _get(company_id, conversation_id)
    await conversation.set({Conversation.outcome: outcome})
    await events.publish(
        company_id, {"type": "conversation.updated", "conversation_id": str(conversation_id)}
    )


async def mark_sent(
    company_id: PydanticObjectId,
    message_id: PydanticObjectId,
    wa_message_id: str | None,
    status: DeliveryStatus = "sent",
) -> None:
    message = await Message.get_scoped(company_id, message_id)
    if message and message.delivery_status == "pending":
        await message.set({Message.wa_message_id: wa_message_id, Message.delivery_status: status})
        await events.publish(
            company_id, {"type": "message.updated", "conversation_id": str(message.conversation_id)}
        )


async def mark_failed(company_id: PydanticObjectId, message_id: PydanticObjectId) -> None:
    message = await Message.get_scoped(company_id, message_id)
    if message:
        await message.set({Message.delivery_status: "failed"})
        await events.publish(
            company_id, {"type": "message.updated", "conversation_id": str(message.conversation_id)}
        )


async def update_delivery(
    company_id: PydanticObjectId, wa_message_id: str, status: DeliveryStatus
) -> None:
    """Status updates from WhatsApp can arrive out of order; a status never goes back."""
    message = await Message.scoped(
        company_id, Message.wa_message_id == wa_message_id
    ).first_or_none()
    if message is None or message.delivery_status in (None, "failed"):
        return
    if status != "failed" and _DELIVERY_ORDER[status] <= _DELIVERY_ORDER[message.delivery_status]:
        return
    await message.set({Message.delivery_status: status})
    await events.publish(
        company_id, {"type": "message.updated", "conversation_id": str(message.conversation_id)}
    )


# --- People in the panel ---------------------------------------------------------------------


async def take_over(current: CurrentUser, conversation_id: PydanticObjectId) -> None:
    conversation = await _get(current.company_id, conversation_id)
    if conversation.status == "closed":
        raise Conflict("La conversación está cerrada.")
    assignee = Assignee(id=current.user_id, name=current.name)
    await _set_status(conversation, "human", assignee, f"Conversación tomada por {current.name}")


async def release(current: CurrentUser, conversation_id: PydanticObjectId) -> None:
    conversation = await _get(current.company_id, conversation_id)
    if conversation.status == "closed":
        raise Conflict("La conversación está cerrada.")
    await _set_status(conversation, "bot", None, "Conversación devuelta al asistente")


async def close(current: CurrentUser, conversation_id: PydanticObjectId) -> None:
    conversation = await _get(current.company_id, conversation_id)
    if conversation.status != "closed":
        await _set_status(conversation, "closed", None, f"Conversación cerrada por {current.name}")


async def send_human_message(
    current: CurrentUser, conversation_id: PydanticObjectId, content: str
) -> Message:
    conversation = await _get(current.company_id, conversation_id)
    if (
        conversation.status != "human"
        or conversation.assigned_to is None
        or conversation.assigned_to.id != current.user_id
    ):
        raise Conflict("Toma la conversación para poder escribir.")
    last = conversation.last_customer_message_at
    if conversation.channel == "whatsapp" and (last is None or utcnow() - last > SERVICE_WINDOW):
        raise Conflict(
            "Han pasado más de 24 horas desde el último mensaje del cliente: "
            "WhatsApp solo permite escribirle con una plantilla aprobada."
        )
    message = await _add_message(
        conversation, "human", content.strip(), author_name=current.name, delivery_status="pending"
    )
    await queue.enqueue(
        "deliver_message", company_id=str(current.company_id), message_id=str(message.id)
    )
    return message


# --- Reading ---------------------------------------------------------------------------------


def to_out(conversation: Conversation) -> ConversationOut:
    return ConversationOut.model_validate(
        {
            "id": str(conversation.id),
            "contact": {
                "id": str(conversation.contact.id),
                "name": conversation.contact.name,
                "phone": conversation.contact.phone,
            },
            "status": conversation.status,
            "assigned_to": (
                {"id": str(conversation.assigned_to.id), "name": conversation.assigned_to.name}
                if conversation.assigned_to
                else None
            ),
            "outcome": conversation.outcome,
            "last_message": conversation.last_message.model_dump(),
        }
    )


def message_out(message: Message) -> MessageOut:
    return MessageOut(
        id=str(message.id), **message.model_dump(include=set(MessageOut.model_fields) - {"id"})
    )


async def list_conversations(
    company_id: PydanticObjectId,
    *,
    status: ConversationStatus | None = None,
    q: str | None = None,
    cursor: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> Page[ConversationOut]:
    query = Conversation.scoped(company_id)
    if status:
        query = query.find(Conversation.status == status)
    if q and q.strip():
        conditions: list[dict] = [
            {"contact.name": {"$regex": re.escape(q.strip()), "$options": "i"}}
        ]
        digits = re.sub(r"\D", "", q)
        if len(digits) >= 3:
            conditions.append({"contact.wa_id": {"$regex": re.escape(digits)}})
        query = query.find({"$or": conditions})
    return await paginate(
        query, sort_field="last_message_at", cursor=cursor, limit=limit, to_item=to_out
    )


async def count_needing_person(company_id: PydanticObjectId) -> int:
    return await Conversation.scoped(company_id, Conversation.status == "human").count()


async def get_detail(
    company_id: PydanticObjectId, conversation_id: PydanticObjectId
) -> ConversationDetailOut:
    conversation = await _get(company_id, conversation_id)
    contact = await _contact(company_id, conversation)
    company = await Company.get(company_id)
    if company is None:
        raise NotFound("El negocio no existe.")
    from app.modules.appointments import service as appointments  # it depends on this module

    upcoming = await appointments.upcoming_for_contact(company_id, contact.id)
    profile = CustomerProfile(
        customer_since=contact.created_at,
        next_appointment=(
            NextAppointment(service=upcoming[0].service_name, starts_at=upcoming[0].starts_at)
            if upcoming
            else None
        ),
        conversation_count=await Conversation.scoped(
            company_id, Conversation.contact.id == contact.id
        ).count(),
        attended_appointment_count=await appointments.attended_count(company_id, contact.id),
        data_consent_at=contact.data_consent_at,
        retention_days=company.retention_days,
    )
    return ConversationDetailOut(**to_out(conversation).model_dump(), profile=profile)


async def list_messages(
    company_id: PydanticObjectId,
    conversation_id: PydanticObjectId,
    *,
    cursor: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> Page[MessageOut]:
    await _get(company_id, conversation_id)
    query = Message.scoped(company_id, Message.conversation_id == conversation_id)
    return await paginate(
        query, sort_field="created_at", cursor=cursor, limit=limit, to_item=message_out
    )


async def recent_messages(
    company_id: PydanticObjectId, conversation_id: PydanticObjectId, limit: int = 20
) -> list[Message]:
    """Oldest first, for the assistant's context."""
    messages = (
        await Message.scoped(company_id, Message.conversation_id == conversation_id)
        .sort([("created_at", -1), ("_id", -1)])
        .limit(limit)
        .to_list()
    )
    return list(reversed(messages))


async def find_open_conversation(company_id: PydanticObjectId, wa_id: str) -> Conversation | None:
    return (
        await Conversation.scoped(
            company_id, Conversation.contact.wa_id == wa_id, Conversation.status != "closed"
        )
        .sort(-Conversation.last_message_at)
        .first_or_none()
    )


async def get_message(company_id: PydanticObjectId, message_id: PydanticObjectId) -> Message:
    message = await Message.get_scoped(company_id, message_id)
    if message is None:
        raise NotFound("El mensaje no existe.")
    return message


async def get_conversation(
    company_id: PydanticObjectId, conversation_id: PydanticObjectId
) -> Conversation:
    return await _get(company_id, conversation_id)

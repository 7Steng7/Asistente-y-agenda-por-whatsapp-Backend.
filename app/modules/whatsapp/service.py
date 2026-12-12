"""WhatsApp webhook, delivery of outgoing messages and the demo simulator (ADR 0007)."""

import hashlib
import hmac
import logging
from typing import Any

from beanie import PydanticObjectId

from app.core import queue
from app.core.config import get_settings
from app.core.errors import Forbidden, Unauthorized
from app.modules.auth.schemas import CurrentUser
from app.modules.companies.models import Company
from app.modules.conversations import service as conversations
from app.modules.conversations.models import Conversation, Message
from app.modules.whatsapp import client

logger = logging.getLogger(__name__)

_MEDIA_NAMES = {
    "audio": "un audio",
    "image": "una imagen",
    "video": "un video",
    "document": "un documento",
    "sticker": "un sticker",
    "location": "una ubicación",
    "contacts": "un contacto",
}
_STATUSES = {"sent", "delivered", "read", "failed"}


# --- Webhook ---------------------------------------------------------------------------------


def check_subscription(mode: str | None, token: str | None, challenge: str | None) -> str:
    expected = get_settings().whatsapp_verify_token
    if (
        mode != "subscribe"
        or expected is None
        or token is None
        or challenge is None
        or not hmac.compare_digest(token.encode(), expected.get_secret_value().encode())
    ):
        raise Forbidden
    return challenge


def check_signature(raw_body: bytes, header: str | None) -> None:
    """X-Hub-Signature-256: HMAC-SHA256 of the raw body with the app secret."""
    secret = get_settings().whatsapp_app_secret
    if secret is None or not header or not header.startswith("sha256="):
        raise Unauthorized
    expected = hmac.new(secret.get_secret_value().encode(), raw_body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, header.removeprefix("sha256=")):
        raise Unauthorized


def _content(message: dict[str, Any]) -> str:
    kind = message.get("type")
    if kind == "text":
        return str(message.get("text", {}).get("body", ""))
    if kind == "interactive":
        interactive = message.get("interactive", {})
        reply = interactive.get("button_reply") or interactive.get("list_reply") or {}
        return str(reply.get("title", ""))
    if kind == "button":
        return str(message.get("button", {}).get("text", ""))
    return f"[El cliente envió {_MEDIA_NAMES.get(str(kind), 'un mensaje que no es texto')}]"


async def process_webhook(payload: dict[str, Any]) -> None:
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            if change.get("field") == "messages":
                await _process_value(change.get("value", {}))


async def _process_value(value: dict[str, Any]) -> None:
    phone_number_id = value.get("metadata", {}).get("phone_number_id")
    company = await Company.find_one(Company.whatsapp_phone_number_id == phone_number_id)
    if company is None:
        logger.warning("Webhook for a phone number that no business owns")
        return

    names = {c.get("wa_id"): c.get("profile", {}).get("name") for c in value.get("contacts", [])}
    for message in value.get("messages", []):
        wa_id = str(message.get("from", ""))
        content = _content(message).strip()
        if not wa_id or not content:
            continue
        result = await conversations.record_incoming(
            company.id,
            wa_id=wa_id,
            name=names.get(wa_id),
            content=content,
            wa_message_id=message.get("id"),
            channel="whatsapp",
        )
        if result.is_new:
            await _ask_assistant(result.conversation)

    for status in value.get("statuses", []):
        if status.get("status") in _STATUSES and status.get("id"):
            await conversations.update_delivery(company.id, status["id"], status["status"])


async def _ask_assistant(conversation: Conversation) -> None:
    current = await conversations.get_conversation(conversation.company_id, conversation.id)
    if current.status == "bot":
        await queue.enqueue(
            "reply_to_customer",
            key=f"reply:{conversation.id}",
            company_id=str(conversation.company_id),
            conversation_id=str(conversation.id),
        )


# --- Outgoing messages (worker) --------------------------------------------------------------


async def deliver(company_id: PydanticObjectId, message_id: PydanticObjectId) -> None:
    """Raises client.TemporaryError so the job is retried."""
    message = await conversations.get_message(company_id, message_id)
    if message.delivery_status != "pending":
        return  # already handled by an earlier attempt
    conversation = await conversations.get_conversation(company_id, message.conversation_id)
    if conversation.channel == "simulator":
        await conversations.mark_sent(company_id, message.id, None, status="delivered")
        return
    company = await Company.get(company_id)
    if company is None or company.whatsapp_phone_number_id is None:
        await conversations.mark_failed(company_id, message.id)
        return
    try:
        wa_message_id = await client.send_text(
            company.whatsapp_phone_number_id, conversation.contact.wa_id, message.content
        )
    except client.PermanentError as exc:
        logger.warning("WhatsApp rejected a message: %s", exc)
        await conversations.mark_failed(company_id, message.id)
        return
    await conversations.mark_sent(company_id, message.id, wa_message_id)


async def give_up_delivery(company_id: PydanticObjectId, message_id: PydanticObjectId) -> None:
    await conversations.mark_failed(company_id, message_id)


# --- Simulator -------------------------------------------------------------------------------


def _simulator_wa_id(current: CurrentUser) -> str:
    return f"sim-{current.user_id}"


async def simulate_customer_message(current: CurrentUser, content: str) -> Conversation:
    result = await conversations.record_incoming(
        current.company_id,
        wa_id=_simulator_wa_id(current),
        name="Cliente de prueba",
        content=content,
        wa_message_id=None,
        channel="simulator",
    )
    await _ask_assistant(result.conversation)
    return result.conversation


async def simulator_conversation(current: CurrentUser) -> tuple[Conversation | None, list[Message]]:
    conversation = await conversations.find_open_conversation(
        current.company_id, _simulator_wa_id(current)
    )
    if conversation is None:
        return None, []
    messages = await conversations.recent_messages(current.company_id, conversation.id, limit=100)
    return conversation, messages


async def reset_simulator(current: CurrentUser) -> None:
    conversation = await conversations.find_open_conversation(
        current.company_id, _simulator_wa_id(current)
    )
    if conversation is not None:
        await conversations.close(current, conversation.id)

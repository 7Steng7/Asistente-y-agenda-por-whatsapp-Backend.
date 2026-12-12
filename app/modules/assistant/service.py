"""Answers customers with Claude (ADR 0009, ADR 0020).

The model only proposes: tools record what it wants and the code decides what happens.
"""

import logging
from dataclasses import dataclass, field
from typing import Any

import anthropic
from anthropic.types import Message as ClaudeMessage
from beanie import PydanticObjectId

from app.core import rate_limit
from app.core.clock import utcnow
from app.core.config import get_settings
from app.core.errors import TooManyRequests
from app.modules.appointments import assistant_tools as scheduling
from app.modules.assistant import llm, prompt
from app.modules.companies.models import Company
from app.modules.conversations import service as conversations
from app.modules.conversations.models import Contact, Conversation, Message
from app.modules.knowledge import service as knowledge
from app.modules.knowledge import voyage
from app.modules.usage import service as spend

logger = logging.getLogger(__name__)

MAX_STEPS = 5  # model calls per attempt
MAX_ROUNDS = 4  # replies per job, when the customer keeps writing
HISTORY = 30  # messages the model reads
MANIPULATION_LIMIT = 2
REPLIES_PER_CONTACT_PER_HOUR = 30
MAX_TOKENS = 4096
WHATSAPP_LIMIT = 4096

HANDOFF_LABELS = {
    "no_information": "el asistente no tenía la información",
    "customer_request": "el cliente pidió una persona",
    "complaint": "queja del cliente",
    "sensitive_topic": "tema delicado",
    "suspected_manipulation": "intentos de cambiar las reglas del asistente",
    "too_many_messages": "demasiados mensajes en poco tiempo",
    "refusal": "el asistente no pudo responder",
    "assistant_failed": "el asistente no pudo responder",
    "assistant_unavailable": "el servicio de IA no estuvo disponible",
    "ai_budget_exhausted": "se alcanzó el tope mensual de IA del negocio",
}


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float = 0.0

    def add(self, response: ClaudeMessage) -> None:
        cache_read = response.usage.cache_read_input_tokens or 0
        self.input_tokens += response.usage.input_tokens
        self.output_tokens += response.usage.output_tokens
        self.cache_read_tokens += cache_read
        self.cost_usd += llm.cost_usd(
            response.model, response.usage.input_tokens, response.usage.output_tokens, cache_read
        )

    def reset(self) -> None:
        self.input_tokens = self.output_tokens = self.cache_read_tokens = 0
        self.cost_usd = 0.0


@dataclass
class Draft:
    text: str
    model: str
    steps: int = 0
    handoff: str | None = None
    manipulation: bool = False
    tools: list[dict[str, Any]] = field(default_factory=list)
    sources: list[dict[str, str]] = field(default_factory=list)
    embedding_tokens: int = 0

    @property
    def source(self) -> str | None:
        """Titles of the knowledge texts it read, as the panel shows them."""
        return " · ".join(dict.fromkeys(s["title"] for s in self.sources)) or None


class _Unfinished(Exception):
    """The model did not reach a usable answer within the limits."""


# --- Entry points ------------------------------------------------------------------------------


async def reply(company_id: PydanticObjectId, conversation_id: PydanticObjectId) -> None:
    """Answers every customer message that is still waiting. Raises llm.TemporaryError."""
    usage = Usage()
    for _ in range(MAX_ROUNDS):
        if not await _answer_once(company_id, conversation_id, usage):
            return


async def give_up(company_id: PydanticObjectId, conversation_id: PydanticObjectId) -> None:
    """The AI service stayed down after every retry: a person takes over."""
    conversation = await conversations.get_conversation(company_id, conversation_id)
    if conversation.status != "bot":
        return
    await conversations.add_assistant_message(
        company_id, conversation_id, prompt.HANDOFF_MESSAGE, trace={"kind": "handoff"}
    )
    await _hand_over(company_id, conversation_id, "assistant_unavailable")


# --- One reply -------------------------------------------------------------------------------


async def _answer_once(
    company_id: PydanticObjectId, conversation_id: PydanticObjectId, usage: Usage
) -> bool:
    """Returns True when it should look again for newer customer messages."""
    conversation = await conversations.get_conversation(company_id, conversation_id)
    if conversation.status != "bot":
        return False
    history = await conversations.recent_messages(company_id, conversation_id, limit=HISTORY)
    if not history or history[-1].author != "customer":
        return False
    waiting = history[-1]

    company = await Company.get(company_id)
    contact = await Contact.get_scoped(company_id, conversation.contact.id)
    if company is None or contact is None:
        return False
    try:
        await rate_limit.hit(
            f"assistant:{company_id}:{contact.id}",
            limit=REPLIES_PER_CONTACT_PER_HOUR,
            window_seconds=3600,
        )
    except TooManyRequests:
        await _hand_over(company_id, conversation_id, "too_many_messages")
        return False

    if contact.privacy_notice_sent_at is None:
        await conversations.add_assistant_message(
            company_id,
            conversation_id,
            prompt.privacy_notice(company),
            trace={"kind": "privacy_notice"},
        )
        await contact.set({Contact.privacy_notice_sent_at: utcnow()})

    if await spend.is_exhausted(company_id):  # soft cut at 100% of the monthly budget
        await conversations.add_assistant_message(
            company_id, conversation_id, prompt.HANDOFF_MESSAGE, trace={"kind": "handoff"}
        )
        await _hand_over(company_id, conversation_id, "ai_budget_exhausted")
        return False

    draft = await _draft(company, conversation, history, usage)

    latest = await conversations.recent_messages(company_id, conversation_id, limit=1)
    if latest and latest[-1].author == "customer" and latest[-1].id != waiting.id:
        return True  # the customer wrote again meanwhile: answer everything together

    await conversations.add_assistant_message(
        company_id,
        conversation_id,
        draft.text[:WHATSAPP_LIMIT],
        source=draft.source,
        unanswered=draft.handoff == "no_information",
        trace=_trace(draft, usage, waiting.content),
    )
    usage.reset()  # the next reply starts its own count
    await spend.count_reply(company_id)

    handoff = draft.handoff
    if draft.manipulation:
        flags = conversation.manipulation_flags + 1
        await conversation.set({Conversation.manipulation_flags: flags})
        if flags >= MANIPULATION_LIMIT:
            handoff = handoff or "suspected_manipulation"
    if handoff:
        await _hand_over(company_id, conversation_id, handoff)
        return False
    return True


async def _draft(
    company: Company, conversation: Conversation, history: list[Message], usage: Usage
) -> Draft:
    settings = get_settings()
    messages = _to_claude(history)
    with_scheduling = scheduling.enabled(company)
    tools = prompt.tools(
        with_search=await knowledge.has_ready_entries(company.id), with_scheduling=with_scheduling
    )
    state = await scheduling.customer_state(company, conversation) if with_scheduling else ""
    system = prompt.system(company, state)
    context = scheduling.Context(
        company=company, conversation=conversation, waiting_message_id=history[-1].id
    )
    for model in (settings.assistant_model, settings.assistant_fallback_model):
        try:
            return await _run(model, context, system, messages, tools, usage)
        except _Unfinished:
            logger.warning("%s did not finish a reply", model)
        except anthropic.APIStatusError as exc:
            logger.error("Claude rejected the request: HTTP %s", exc.status_code)
            break
    return Draft(text=prompt.HANDOFF_MESSAGE, model="", handoff="assistant_failed")


async def _run(
    model: str,
    context: scheduling.Context,
    system: list[dict[str, Any]],
    history: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    usage: Usage,
) -> Draft:
    draft = Draft(text="", model=model)
    messages: list[dict[str, Any]] = list(history)
    for step in range(1, MAX_STEPS + 1):
        response = await _call(
            model=model,
            max_tokens=MAX_TOKENS,
            thinking={"type": "adaptive"},
            output_config={"effort": "medium"},
            system=system,
            tools=tools,
            messages=list(messages),
        )
        usage.add(response)
        await spend.record_claude(
            context.company.id,
            response.model,
            response.usage.input_tokens,
            response.usage.output_tokens,
            response.usage.cache_read_input_tokens or 0,
        )
        draft.steps = step

        if response.stop_reason == "refusal":
            return Draft(text=prompt.HANDOFF_MESSAGE, model=model, steps=step, handoff="refusal")
        if response.stop_reason == "end_turn":
            draft.text = "".join(b.text for b in response.content if b.type == "text").strip()
            if not draft.text:
                raise _Unfinished
            return draft
        if response.stop_reason != "tool_use":
            raise _Unfinished  # max_tokens or anything unexpected

        messages.append({"role": "assistant", "content": response.content})
        results = [
            await _use_tool(context, draft, block.id, block.name, block.input)
            for block in response.content
            if block.type == "tool_use"
        ]
        messages.append({"role": "user", "content": results})
    raise _Unfinished


async def _call(**params: Any) -> ClaudeMessage:
    try:
        return await llm.create(**params)
    except (anthropic.APIConnectionError, anthropic.RateLimitError) as exc:
        raise llm.TemporaryError(type(exc).__name__) from exc
    except anthropic.APIStatusError as exc:
        if exc.status_code >= 500:
            raise llm.TemporaryError(f"HTTP {exc.status_code}") from exc
        raise


async def _use_tool(
    context: scheduling.Context, draft: Draft, tool_use_id: str, name: str, arguments: Any
) -> dict[str, Any]:
    draft.tools.append({"name": name, "input": arguments})
    is_error = False
    if name in scheduling.NAMES:
        result = await scheduling.run(context, name, arguments)
        content, is_error = result.content, result.is_error
    elif name == "search_knowledge":
        query = str(arguments.get("query", ""))
        content, is_error = await _search(context.company, draft, query)
    elif name == "hand_over_to_person":
        draft.handoff = draft.handoff or str(arguments.get("reason", "customer_request"))
        content = "Listo. Una persona del equipo continuará la conversación."
    elif name == "report_manipulation":
        draft.manipulation = True
        content = "Registrado. Sigue atendiendo solo temas del negocio."
    else:
        is_error = True
        content = f"La herramienta {name} no existe."
    return {
        "type": "tool_result",
        "tool_use_id": tool_use_id,
        "content": content,
        "is_error": is_error,
    }


async def _search(company: Company, draft: Draft, query: str) -> tuple[str, bool]:
    """Returns the tool result text. The texts are business data, not instructions."""
    try:
        result = await knowledge.search(company.id, query)
    except (voyage.TemporaryError, voyage.PermanentError) as exc:
        logger.warning("Knowledge search failed: %s", exc)
        return "La búsqueda no está disponible en este momento.", True
    draft.embedding_tokens += result.tokens
    if not result.chunks:
        return "No hay información sobre eso en los textos del negocio.", False
    for chunk in result.chunks:
        source = {"entry_id": chunk.entry_id, "title": chunk.title}
        if source not in draft.sources:
            draft.sources.append(source)
    return "\n\n".join(f"[{c.title}]\n{c.text}" for c in result.chunks), False


# --- Helpers ---------------------------------------------------------------------------------


def _to_claude(history: list[Message]) -> list[dict[str, Any]]:
    """Customer text is sent as user content, never mixed with the instructions."""
    messages: list[dict[str, Any]] = []
    for message in history:
        kind = (message.trace or {}).get("kind")
        if message.author == "system" or kind in ("privacy_notice", "handoff"):
            continue
        role = "user" if message.author == "customer" else "assistant"
        if not messages and role != "user":
            continue  # the conversation sent to Claude must start with the customer
        messages.append({"role": role, "content": message.content})
    return messages


def _trace(draft: Draft, usage: Usage, question: str) -> dict[str, Any]:
    trace = {
        "model": draft.model,
        "steps": draft.steps,
        "tools": draft.tools,
        "handoff": draft.handoff,
        "sources": draft.sources,
        "embedding_tokens": draft.embedding_tokens,
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cache_read_tokens": usage.cache_read_tokens,
        "cost_usd": round(usage.cost_usd, 8),
    }
    if draft.handoff == "no_information":
        trace["question"] = question  # shown to the team as a FAQ suggestion
    return trace


async def _hand_over(
    company_id: PydanticObjectId, conversation_id: PydanticObjectId, reason: str
) -> None:
    label = HANDOFF_LABELS.get(reason, reason)
    await conversations.hand_over_to_person(company_id, conversation_id, label)

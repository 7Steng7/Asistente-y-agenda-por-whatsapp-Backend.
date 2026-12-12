"""Business settings and FAQ suggestions (ADR 0023)."""

import secrets

from beanie import PydanticObjectId

from app.core.errors import Conflict, NotFound
from app.modules.auth.schemas import CurrentUser
from app.modules.companies.models import Company, Faq, Service
from app.modules.companies.schemas import (
    CompanyPatch,
    CompanySettingsOut,
    FaqCreate,
    FaqSuggestionOut,
)
from app.modules.conversations.models import Message

MAX_FAQS = 100


async def _company(company_id: PydanticObjectId) -> Company:
    company = await Company.get(company_id)
    if company is None:
        raise NotFound("El negocio no existe.")
    return company


def settings_out(company: Company) -> CompanySettingsOut:
    return CompanySettingsOut(
        id=str(company.id),
        name=company.name,
        timezone=company.timezone,
        about=company.about,
        faqs=company.faqs,
        services=company.services,
        opening_hours=company.opening_hours,
        booking=company.booking,
        retention_days=company.retention_days,
        whatsapp_connected=company.whatsapp_phone_number_id is not None,
    )


async def get_settings(company_id: PydanticObjectId) -> CompanySettingsOut:
    return settings_out(await _company(company_id))


async def update_settings(current: CurrentUser, patch: CompanyPatch) -> CompanySettingsOut:
    company = await _company(current.company_id)
    changes = patch.model_dump(exclude_unset=True, exclude_none=True)
    if "services" in changes:
        changes["services"] = [
            Service(**{**s, "id": s.get("id") or secrets.token_hex(4)}) for s in changes["services"]
        ]
    updated = Company.model_validate({**company.model_dump(by_alias=True), **changes})
    await updated.save()
    return settings_out(updated)


# --- FAQ suggestions -------------------------------------------------------------------------


async def faq_suggestions(company_id: PydanticObjectId) -> list[FaqSuggestionOut]:
    """Questions the assistant could not answer, newest first."""
    messages = (
        await Message.scoped(
            company_id,
            Message.author == "assistant",
            Message.unanswered == True,  # noqa: E712 - a MongoDB filter, not a comparison
            Message.suggestion_closed == False,  # noqa: E712
        )
        .sort(-Message.created_at)
        .limit(50)
        .to_list()
    )
    return [
        FaqSuggestionOut(
            id=str(m.id),
            question=str((m.trace or {}).get("question", "")),
            conversation_id=str(m.conversation_id),
            created_at=m.created_at,
        )
        for m in messages
        if (m.trace or {}).get("question")
    ]


async def add_faq(current: CurrentUser, body: FaqCreate) -> Faq:
    company = await _company(current.company_id)
    if len(company.faqs) >= MAX_FAQS:
        raise Conflict(f"El negocio ya tiene {MAX_FAQS} preguntas frecuentes.")
    faq = Faq(question=body.question, answer=body.answer)
    await company.set({Company.faqs: [*company.faqs, faq]})
    if body.suggestion_id:
        await close_suggestion(current, body.suggestion_id)
    return faq


async def close_suggestion(current: CurrentUser, suggestion_id: str) -> None:
    try:
        message_id = PydanticObjectId(suggestion_id)
    except Exception as exc:
        raise NotFound("La sugerencia no existe.") from exc
    message = await Message.get_scoped(current.company_id, message_id)
    if message is None or not message.unanswered:
        raise NotFound("La sugerencia no existe.")
    await message.set({Message.suggestion_closed: True})

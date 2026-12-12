"""Business settings and FAQ suggestions (ADR 0023)."""

import secrets

from beanie import PydanticObjectId

from app.core.errors import Conflict, NotFound
from app.modules.auth.schemas import CurrentUser
from app.modules.conversations.models import Message
from app.modules.tenants.models import Faq, Service, Tenant
from app.modules.tenants.schemas import (
    FaqCreate,
    FaqSuggestionOut,
    TenantPatch,
    TenantSettingsOut,
)

MAX_FAQS = 100


async def _tenant(tenant_id: PydanticObjectId) -> Tenant:
    tenant = await Tenant.get(tenant_id)
    if tenant is None:
        raise NotFound("El negocio no existe.")
    return tenant


def settings_out(tenant: Tenant) -> TenantSettingsOut:
    return TenantSettingsOut(
        id=str(tenant.id),
        name=tenant.name,
        timezone=tenant.timezone,
        about=tenant.about,
        faqs=tenant.faqs,
        services=tenant.services,
        opening_hours=tenant.opening_hours,
        booking=tenant.booking,
        retention_days=tenant.retention_days,
        whatsapp_connected=tenant.whatsapp_phone_number_id is not None,
    )


async def get_settings(tenant_id: PydanticObjectId) -> TenantSettingsOut:
    return settings_out(await _tenant(tenant_id))


async def update_settings(current: CurrentUser, patch: TenantPatch) -> TenantSettingsOut:
    tenant = await _tenant(current.tenant_id)
    changes = patch.model_dump(exclude_unset=True, exclude_none=True)
    if "services" in changes:
        changes["services"] = [
            Service(**{**s, "id": s.get("id") or secrets.token_hex(4)}) for s in changes["services"]
        ]
    updated = Tenant.model_validate({**tenant.model_dump(by_alias=True), **changes})
    await updated.save()
    return settings_out(updated)


# --- FAQ suggestions -------------------------------------------------------------------------


async def faq_suggestions(tenant_id: PydanticObjectId) -> list[FaqSuggestionOut]:
    """Questions the assistant could not answer, newest first."""
    messages = (
        await Message.scoped(
            tenant_id,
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
    tenant = await _tenant(current.tenant_id)
    if len(tenant.faqs) >= MAX_FAQS:
        raise Conflict(f"El negocio ya tiene {MAX_FAQS} preguntas frecuentes.")
    faq = Faq(question=body.question, answer=body.answer)
    await tenant.set({Tenant.faqs: [*tenant.faqs, faq]})
    if body.suggestion_id:
        await close_suggestion(current, body.suggestion_id)
    return faq


async def close_suggestion(current: CurrentUser, suggestion_id: str) -> None:
    try:
        message_id = PydanticObjectId(suggestion_id)
    except Exception as exc:
        raise NotFound("La sugerencia no existe.") from exc
    message = await Message.get_scoped(current.tenant_id, message_id)
    if message is None or not message.unanswered:
        raise NotFound("La sugerencia no existe.")
    await message.set({Message.suggestion_closed: True})

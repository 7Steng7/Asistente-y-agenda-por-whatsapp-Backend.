"""AI spend per business and month, with alert at 80% and soft cut at 100% (ADR 0009, 0024)."""

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from beanie import PydanticObjectId
from pymongo import ReturnDocument

from app.core import clock, events
from app.core.errors import NotFound
from app.modules.assistant import llm
from app.modules.companies.models import Company
from app.modules.usage.models import UsageMonth
from app.modules.usage.schemas import MonthOut, UsageOut

WARNING_SHARE = 0.8
VOYAGE_PRICE = 0.02  # USD per million tokens, voyage-4-lite (ADR 0017)


async def _company(company_id: PydanticObjectId) -> Company:
    company = await Company.get(company_id)
    if company is None:
        raise NotFound("El negocio no existe.")
    return company


def month_key(company: Company, now: datetime | None = None) -> str:
    local = (now or clock.utcnow()).astimezone(ZoneInfo(company.timezone))
    return f"{local:%Y-%m}"


async def record_claude(
    company_id: PydanticObjectId, model: str, input_tokens: int, output_tokens: int, cache_read: int
) -> None:
    await _add(
        company_id,
        cost=llm.cost_usd(model, input_tokens, output_tokens, cache_read),
        claude_input_tokens=input_tokens,
        claude_output_tokens=output_tokens,
        claude_cache_read_tokens=cache_read,
    )


async def record_embeddings(company_id: PydanticObjectId, tokens: int) -> None:
    if tokens:
        await _add(company_id, cost=tokens * VOYAGE_PRICE / 1_000_000, embedding_tokens=tokens)


async def count_reply(company_id: PydanticObjectId) -> None:
    await _add(company_id, cost=0.0, replies=1)


async def _add(company_id: PydanticObjectId, *, cost: float, **counters: int) -> None:
    company = await _company(company_id)
    now = clock.utcnow()
    month = await UsageMonth.get_pymongo_collection().find_one_and_update(
        {"company_id": company_id, "month": month_key(company, now)},
        {"$inc": {"cost_usd": cost, **counters}, "$set": {"updated_at": now}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    await _maybe_alert(company, month, cost, now)


async def _maybe_alert(company: Company, month: dict[str, Any], cost: float, now: datetime) -> None:
    """Each threshold is announced once a month, by whichever write crosses it."""
    budget = company.ai_monthly_budget_usd
    if cost <= 0 or budget <= 0:
        return
    for share, field, kind in (
        (WARNING_SHARE, "warning_at", "usage.warning"),
        (1.0, "limit_reached_at", "usage.limit_reached"),
    ):
        if month["cost_usd"] >= budget * share and month.get(field) is None:
            claimed = await UsageMonth.get_pymongo_collection().update_one(
                {"_id": month["_id"], field: None}, {"$set": {field: now}}
            )
            if claimed.modified_count:
                await events.publish(company.id, {"type": kind, "month": month["month"]})


async def is_exhausted(company_id: PydanticObjectId) -> bool:
    company = await _company(company_id)
    month = await UsageMonth.scoped(
        company_id, UsageMonth.month == month_key(company)
    ).first_or_none()
    return month is not None and month.cost_usd >= company.ai_monthly_budget_usd


def _month_out(month: UsageMonth | None, key: str, budget: float) -> MonthOut:
    cost = month.cost_usd if month else 0.0
    percent = round(cost / budget * 100) if budget > 0 else 0
    status = (
        "exhausted" if cost >= budget else "warning" if cost >= budget * WARNING_SHARE else "ok"
    )
    return MonthOut(
        month=key,
        cost_usd=round(cost, 6),
        budget_usd=budget,
        percent=percent,
        status=status,
        replies=month.replies if month else 0,
        claude_input_tokens=month.claude_input_tokens if month else 0,
        claude_output_tokens=month.claude_output_tokens if month else 0,
        embedding_tokens=month.embedding_tokens if month else 0,
    )


async def overview(company_id: PydanticObjectId) -> UsageOut:
    company = await _company(company_id)
    key = month_key(company)
    months = await UsageMonth.scoped(company_id).sort(-UsageMonth.month).limit(12).to_list()
    current = next((m for m in months if m.month == key), None)
    budget = company.ai_monthly_budget_usd
    return UsageOut(
        current=_month_out(current, key, budget),
        history=[_month_out(m, m.month, budget) for m in months],
    )

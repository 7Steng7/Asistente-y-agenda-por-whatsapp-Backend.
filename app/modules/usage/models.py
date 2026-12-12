from datetime import datetime

from pydantic import Field
from pymongo import ASCENDING, IndexModel

from app.core.clock import utcnow
from app.core.scoping import CompanyDocument


class UsageMonth(CompanyDocument):
    """AI spend of one business in one month (business time zone). Updated with $inc."""

    month: str  # "2026-12"
    claude_input_tokens: int = 0
    claude_output_tokens: int = 0
    claude_cache_read_tokens: int = 0
    embedding_tokens: int = 0
    replies: int = 0
    cost_usd: float = 0.0
    warning_at: datetime | None = None
    limit_reached_at: datetime | None = None
    updated_at: datetime = Field(default_factory=utcnow)

    class Settings:
        name = "usage_months"
        indexes = [  # noqa: RUF012
            IndexModel([("company_id", ASCENDING), ("month", ASCENDING)], unique=True)
        ]

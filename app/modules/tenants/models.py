from datetime import datetime

from beanie import Document
from pydantic import Field

from app.core.clock import utcnow


class Tenant(Document):
    """A business. The only collection without tenant_id: it is the tenant."""

    name: str
    timezone: str
    retention_days: int = 90
    created_at: datetime = Field(default_factory=utcnow)

    class Settings:
        name = "tenants"

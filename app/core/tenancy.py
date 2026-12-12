"""Base for every document that belongs to a business (ADR 0003).

Queries go through `scoped()` / `get_scoped()`, which always add the tenant filter.
"""

from typing import Any, Self

from beanie import Document, PydanticObjectId
from beanie.odm.queries.find import FindMany


class TenantDocument(Document):
    tenant_id: PydanticObjectId

    @classmethod
    def scoped(
        cls, tenant_id: PydanticObjectId, *filters: Any, session: Any = None
    ) -> FindMany[Self]:
        return cls.find(cls.tenant_id == tenant_id, *filters, session=session)

    @classmethod
    async def get_scoped(
        cls, tenant_id: PydanticObjectId, document_id: PydanticObjectId
    ) -> Self | None:
        return await cls.find_one(cls.id == document_id, cls.tenant_id == tenant_id)

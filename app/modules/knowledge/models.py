from datetime import datetime
from typing import Literal

from beanie import PydanticObjectId
from pydantic import Field
from pymongo import ASCENDING, DESCENDING, IndexModel

from app.core.clock import utcnow
from app.core.tenancy import TenantDocument

EntryStatus = Literal["pending", "ready", "failed"]


class KnowledgeEntry(TenantDocument):
    """A text the business wrote for the assistant: policies, treatments, directions..."""

    title: str
    content: str
    status: EntryStatus = "pending"
    chunk_count: int = 0
    embedding_tokens: int = 0
    created_by: str
    created_at: datetime = Field(default_factory=utcnow)

    class Settings:
        name = "knowledge_entries"
        indexes = [  # noqa: RUF012
            IndexModel([("tenant_id", ASCENDING), ("created_at", DESCENDING), ("_id", DESCENDING)]),
            IndexModel([("tenant_id", ASCENDING), ("status", ASCENDING)]),
        ]


class KnowledgeChunk(TenantDocument):
    """A piece of an entry with its embedding (ADR 0017). Searched with Atlas Vector Search."""

    entry_id: PydanticObjectId
    title: str
    text: str
    position: int
    embedding: list[float]

    class Settings:
        name = "knowledge_chunks"
        indexes = [IndexModel([("tenant_id", ASCENDING), ("entry_id", ASCENDING)])]  # noqa: RUF012


VECTOR_INDEX = "knowledge_vector"
DIMENSIONS = 1024
VECTOR_INDEX_DEFINITION = {
    "fields": [
        {
            "type": "vector",
            "path": "embedding",
            "numDimensions": DIMENSIONS,
            "similarity": "cosine",
        },
        # Every search filters by business (ADR 0003).
        {"type": "filter", "path": "tenant_id"},
    ]
}

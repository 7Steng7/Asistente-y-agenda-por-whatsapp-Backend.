from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, StringConstraints

from app.modules.knowledge.models import EntryStatus

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Content = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20_000)]


class EntryIn(BaseModel):
    title: Title
    content: Content


class EntryOut(BaseModel):
    id: str
    title: str
    content: str
    status: EntryStatus
    chunk_count: int
    created_by: str
    created_at: datetime

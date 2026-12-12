"""Cursor pagination for lists sorted from newest to oldest (ADR 0006)."""

import base64
import binascii
import json
from collections.abc import Callable
from datetime import datetime
from typing import Any

from beanie import PydanticObjectId
from beanie.odm.queries.find import FindMany
from bson.errors import InvalidId
from pydantic import BaseModel

from app.core.errors import BadRequest

DEFAULT_LIMIT = 20
MAX_LIMIT = 100


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None


def encode_cursor(sort_value: datetime, document_id: PydanticObjectId) -> str:
    raw = json.dumps([sort_value.isoformat(), str(document_id)]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, PydanticObjectId]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        sort_value, document_id = json.loads(raw)
        return datetime.fromisoformat(sort_value), PydanticObjectId(document_id)
    except (ValueError, TypeError, InvalidId, binascii.Error, json.JSONDecodeError) as exc:
        raise BadRequest("Cursor inválido.") from exc


async def paginate[D, T](
    query: FindMany[D],
    *,
    sort_field: str,
    cursor: str | None,
    limit: int,
    to_item: Callable[[D], T],
) -> Page[T]:
    """Keyset pagination on (sort_field, _id), both descending."""
    if cursor:
        value, document_id = decode_cursor(cursor)
        after: dict[str, Any] = {
            "$or": [
                {sort_field: {"$lt": value}},
                {sort_field: value, "_id": {"$lt": document_id}},
            ]
        }
        query = query.find(after)
    limit = max(1, min(limit, MAX_LIMIT))
    documents = await query.sort([(sort_field, -1), ("_id", -1)]).limit(limit + 1).to_list()
    next_cursor = None
    if len(documents) > limit:
        documents = documents[:limit]
        last = documents[-1]
        next_cursor = encode_cursor(getattr(last, sort_field), last.id)  # type: ignore[attr-defined]
    return Page(items=[to_item(document) for document in documents], next_cursor=next_cursor)

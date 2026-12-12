"""Knowledge base for the assistant: entries, embeddings and vector search (ADR 0017)."""

import logging
from dataclasses import dataclass, field

from beanie import PydanticObjectId
from pymongo.errors import OperationFailure

from app.core import queue
from app.core.errors import Conflict, NotFound
from app.core.pagination import Page, paginate
from app.modules.auth.schemas import CurrentUser
from app.modules.knowledge import voyage
from app.modules.knowledge.chunking import split_text
from app.modules.knowledge.models import VECTOR_INDEX, KnowledgeChunk, KnowledgeEntry
from app.modules.knowledge.schemas import EntryOut
from app.modules.usage import service as usage

logger = logging.getLogger(__name__)

MAX_ENTRIES = 200
SEARCH_RESULTS = 4
MIN_SCORE = 0.5  # cosine similarity mapped by Atlas to (1 + cos) / 2


@dataclass
class Chunk:
    entry_id: str
    title: str
    text: str
    score: float


@dataclass
class SearchResult:
    chunks: list[Chunk] = field(default_factory=list)
    tokens: int = 0


# --- Entries (panel) -------------------------------------------------------------------------


async def create_entry(current: CurrentUser, title: str, content: str) -> KnowledgeEntry:
    if await KnowledgeEntry.scoped(current.company_id).count() >= MAX_ENTRIES:
        raise Conflict(f"La base de conocimiento admite hasta {MAX_ENTRIES} textos.")
    entry = KnowledgeEntry(
        company_id=current.company_id,
        title=title.strip(),
        content=content.strip(),
        created_by=current.name,
    )
    await entry.insert()
    await queue.enqueue(
        "index_knowledge",
        key=f"knowledge:{entry.id}",
        company_id=str(current.company_id),
        entry_id=str(entry.id),
    )
    return entry


async def list_entries(
    company_id: PydanticObjectId, *, cursor: str | None, limit: int
) -> Page[EntryOut]:
    return await paginate(
        KnowledgeEntry.scoped(company_id),
        sort_field="created_at",
        cursor=cursor,
        limit=limit,
        to_item=entry_out,
    )


async def delete_entry(current: CurrentUser, entry_id: PydanticObjectId) -> None:
    entry = await KnowledgeEntry.get_scoped(current.company_id, entry_id)
    if entry is None:
        raise NotFound("El texto no existe.")
    await KnowledgeChunk.scoped(current.company_id, KnowledgeChunk.entry_id == entry.id).delete()
    await entry.delete()


def entry_out(entry: KnowledgeEntry) -> EntryOut:
    return EntryOut(
        id=str(entry.id),
        title=entry.title,
        content=entry.content,
        status=entry.status,
        chunk_count=entry.chunk_count,
        created_by=entry.created_by,
        created_at=entry.created_at,
    )


# --- Indexing (worker) -----------------------------------------------------------------------


async def index_entry(company_id: PydanticObjectId, entry_id: PydanticObjectId) -> None:
    """Raises voyage.TemporaryError so the job is retried."""
    entry = await KnowledgeEntry.get_scoped(company_id, entry_id)
    if entry is None:
        return  # deleted before the worker got to it
    texts = split_text(entry.content)
    try:
        embeddings = await voyage.embed([f"{entry.title}\n\n{t}" for t in texts], "document")
    except voyage.PermanentError as exc:
        logger.warning("Voyage rejected a knowledge entry: %s", exc)
        await mark_failed(company_id, entry_id)
        return

    await usage.record_embeddings(company_id, embeddings.tokens)
    await KnowledgeChunk.scoped(company_id, KnowledgeChunk.entry_id == entry.id).delete()
    if texts:
        await KnowledgeChunk.insert_many(
            [
                KnowledgeChunk(
                    company_id=company_id,
                    entry_id=entry.id,
                    title=entry.title,
                    text=text,
                    position=position,
                    embedding=vector,
                )
                for position, (text, vector) in enumerate(
                    zip(texts, embeddings.vectors, strict=True)
                )
            ]
        )
    await entry.set(
        {
            KnowledgeEntry.status: "ready",
            KnowledgeEntry.chunk_count: len(texts),
            KnowledgeEntry.embedding_tokens: embeddings.tokens,
        }
    )


async def mark_failed(company_id: PydanticObjectId, entry_id: PydanticObjectId) -> None:
    entry = await KnowledgeEntry.get_scoped(company_id, entry_id)
    if entry is not None:
        await entry.set({KnowledgeEntry.status: "failed"})


# --- Search (assistant) ----------------------------------------------------------------------


async def has_ready_entries(company_id: PydanticObjectId) -> bool:
    return await KnowledgeEntry.scoped(company_id, KnowledgeEntry.status == "ready").count() > 0


async def search(company_id: PydanticObjectId, query: str) -> SearchResult:
    """Raises voyage.TemporaryError or voyage.PermanentError."""
    embeddings = await voyage.embed([query], "query")
    await usage.record_embeddings(company_id, embeddings.tokens)
    pipeline = [
        {
            "$vectorSearch": {
                "index": VECTOR_INDEX,
                "path": "embedding",
                "queryVector": embeddings.vectors[0],
                "numCandidates": SEARCH_RESULTS * 15,
                "limit": SEARCH_RESULTS,
                "filter": {"company_id": company_id},
            }
        },
        {
            "$project": {
                "_id": 0,
                "entry_id": 1,
                "title": 1,
                "text": 1,
                "score": {"$meta": "vectorSearchScore"},
            }
        },
    ]
    try:
        rows = await KnowledgeChunk.get_pymongo_collection().aggregate(pipeline)
        chunks = [
            Chunk(entry_id=str(r["entry_id"]), title=r["title"], text=r["text"], score=r["score"])
            async for r in rows
            if r["score"] >= MIN_SCORE
        ]
    except OperationFailure as exc:
        # The index is still being built (new deployment): answer without the knowledge base.
        logger.warning("Vector search unavailable: %s", exc.code)
        chunks = []
    return SearchResult(chunks=chunks, tokens=embeddings.tokens)

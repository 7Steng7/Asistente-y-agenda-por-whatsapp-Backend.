from beanie import init_beanie
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.operations import SearchIndexModel

from app.core.config import Settings
from app.modules.appointments.models import Appointment, AppointmentSlot
from app.modules.auth.models import Session, User
from app.modules.companies.models import Company, Invitation
from app.modules.conversations.models import Contact, Conversation, Message
from app.modules.knowledge.models import (
    VECTOR_INDEX,
    VECTOR_INDEX_DEFINITION,
    KnowledgeChunk,
    KnowledgeEntry,
)
from app.modules.usage.models import UsageMonth

DOCUMENT_MODELS = [
    Company,
    User,
    Session,
    Contact,
    Conversation,
    Message,
    KnowledgeEntry,
    KnowledgeChunk,
    Appointment,
    AppointmentSlot,
    Invitation,
    UsageMonth,
]


async def init_db(settings: Settings) -> AsyncMongoClient:
    # tz_aware: dates come back in UTC with their time zone, like they are stored.
    client: AsyncMongoClient = AsyncMongoClient(
        settings.mongodb_uri.get_secret_value(), tz_aware=True
    )
    database = client[settings.mongodb_db]
    await init_beanie(database=database, document_models=DOCUMENT_MODELS)
    await ensure_vector_index(database)
    return client


async def ensure_vector_index(database: AsyncDatabase) -> None:
    """Atlas Search indexes are not created by Beanie. Building one takes a few seconds."""
    collection = database[KnowledgeChunk.Settings.name]
    existing = await (await collection.list_search_indexes(VECTOR_INDEX)).to_list()
    if not existing:
        await collection.create_search_index(
            SearchIndexModel(
                definition=VECTOR_INDEX_DEFINITION, name=VECTOR_INDEX, type="vectorSearch"
            )
        )


async def vector_index_ready(database: AsyncDatabase) -> bool:
    collection = database[KnowledgeChunk.Settings.name]
    indexes = await (await collection.list_search_indexes(VECTOR_INDEX)).to_list()
    return bool(indexes) and bool(indexes[0].get("queryable"))

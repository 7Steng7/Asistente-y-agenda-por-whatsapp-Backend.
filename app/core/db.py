from beanie import init_beanie
from pymongo import AsyncMongoClient

from app.core.config import Settings
from app.modules.auth.models import Session, User
from app.modules.conversations.models import Contact, Conversation, Message
from app.modules.tenants.models import Tenant

DOCUMENT_MODELS = [Tenant, User, Session, Contact, Conversation, Message]


async def init_db(settings: Settings) -> AsyncMongoClient:
    # tz_aware: dates come back in UTC with their time zone, like they are stored.
    client: AsyncMongoClient = AsyncMongoClient(
        settings.mongodb_uri.get_secret_value(), tz_aware=True
    )
    await init_beanie(database=client[settings.mongodb_db], document_models=DOCUMENT_MODELS)
    return client

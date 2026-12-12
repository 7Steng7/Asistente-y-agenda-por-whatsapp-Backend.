from datetime import datetime
from typing import Literal

from beanie import PydanticObjectId
from pydantic import Field
from pymongo import ASCENDING, IndexModel

from app.core.clock import utcnow
from app.core.scoping import CompanyDocument

Role = Literal["owner", "reception"]


class User(CompanyDocument):
    email: str
    name: str
    role: Role
    password_hash: str
    is_active: bool = True
    created_at: datetime = Field(default_factory=utcnow)

    class Settings:
        name = "users"
        indexes = [  # noqa: RUF012
            # Unique across businesses: login finds the business from the email.
            IndexModel([("email", ASCENDING)], unique=True),
            IndexModel([("company_id", ASCENDING), ("role", ASCENDING)]),
        ]


class Session(CompanyDocument):
    user_id: PydanticObjectId
    token_hash: str
    created_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime

    class Settings:
        name = "sessions"
        indexes = [  # noqa: RUF012
            IndexModel([("token_hash", ASCENDING)], unique=True),
            IndexModel([("company_id", ASCENDING), ("user_id", ASCENDING)]),
            IndexModel([("expires_at", ASCENDING)], expireAfterSeconds=0),
        ]

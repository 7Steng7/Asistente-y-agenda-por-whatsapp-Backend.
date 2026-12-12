import asyncio
import os
import uuid
from collections.abc import AsyncIterator, Iterator

import pytest
from httpx import ASGITransport, AsyncClient
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import HealthcheckWaitStrategy, LogMessageWaitStrategy

from app.core.config import get_settings

MONGO_IMAGE = "mongodb/mongodb-atlas-local:8"
REDIS_IMAGE = "redis:8-alpine"
ORIGIN = "http://localhost:5173"
WHATSAPP_APP_SECRET = "test-app-secret-" + "w" * 32


@pytest.fixture(scope="session")
def mongodb_uri() -> Iterator[str]:
    """A real MongoDB (ADR 0010). TEST_MONGODB_URI reuses one that is already running."""
    if uri := os.environ.get("TEST_MONGODB_URI"):
        yield uri
        return
    container = (
        DockerContainer(MONGO_IMAGE)
        .with_exposed_ports(27017)
        .waiting_for(HealthcheckWaitStrategy().with_startup_timeout(120))
    )
    with container:
        host, port = container.get_container_host_ip(), container.get_exposed_port(27017)
        yield f"mongodb://{host}:{port}/?directConnection=true"


@pytest.fixture(scope="session")
def redis_url() -> Iterator[str]:
    """A real Redis. TEST_REDIS_URL reuses one that is already running."""
    if url := os.environ.get("TEST_REDIS_URL"):
        yield url
        return
    container = (
        DockerContainer(REDIS_IMAGE)
        .with_exposed_ports(6379)
        .waiting_for(LogMessageWaitStrategy("Ready to accept connections"))
    )
    with container:
        yield f"redis://{container.get_container_host_ip()}:{container.get_exposed_port(6379)}/0"


@pytest.fixture(scope="session")
def test_env(mongodb_uri: str, redis_url: str) -> Iterator[None]:
    values = {
        "ENVIRONMENT": "test",
        "MONGODB_URI": mongodb_uri,
        "MONGODB_DB": f"test_{uuid.uuid4().hex[:8]}",
        "SESSION_SECRET": "test-session-secret-" + "s" * 32,
        "PASSWORD_PEPPER": "test-password-pepper-" + "p" * 32,
        "ALLOWED_ORIGINS": f'["{ORIGIN}"]',
        "REDIS_URL": redis_url,
        "WHATSAPP_APP_SECRET": WHATSAPP_APP_SECRET,
        "WHATSAPP_VERIFY_TOKEN": "test-verify-token",
        "WHATSAPP_ACCESS_TOKEN": "test-access-token",
        "VOYAGE_API_KEY": "test-voyage-key",
    }
    previous = {key: os.environ.get(key) for key in values}
    os.environ.update(values)
    get_settings.cache_clear()
    yield
    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    get_settings.cache_clear()


@pytest.fixture(scope="session")
async def database(test_env: None) -> AsyncIterator[None]:
    from app.core.db import DOCUMENT_MODELS, init_db, vector_index_ready

    client = await init_db(get_settings())
    database = client[get_settings().mongodb_db]
    for _ in range(150):  # Atlas builds the vector index in the background
        if await vector_index_ready(database):
            break
        await asyncio.sleep(0.2)
    yield
    await client.drop_database(get_settings().mongodb_db)
    await client.close()
    assert DOCUMENT_MODELS


@pytest.fixture(autouse=True)
async def clean_database(request: pytest.FixtureRequest) -> AsyncIterator[None]:
    yield
    if "database" in request.fixturenames:
        from app.core.db import DOCUMENT_MODELS
        from app.core.redis import get_redis

        for model in DOCUMENT_MODELS:
            await model.get_pymongo_collection().delete_many({})
        await get_redis().flushdb()


class RecordedJobs(list):
    def named(self, function: str) -> list[dict]:
        return [kwargs for name, kwargs in self if name == function]


@pytest.fixture(autouse=True)
def jobs(monkeypatch: pytest.MonkeyPatch) -> RecordedJobs:
    """Background jobs are recorded instead of queued; tests run them explicitly."""
    from app.core import queue

    recorded = RecordedJobs()

    async def record(function: str, *, key: str | None = None, **kwargs: object) -> None:
        recorded.append((function, kwargs))

    monkeypatch.setattr(queue, "enqueue", record)
    return recorded


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Events published to the panel, still sent to Redis."""
    from app.core import events as panel_events

    published: list[dict] = []
    original = panel_events.publish

    async def record(company_id: object, event: dict) -> None:
        published.append(event)
        await original(company_id, event)

    monkeypatch.setattr(panel_events, "publish", record)
    return published


@pytest.fixture
async def client(database: None) -> AsyncIterator[AsyncClient]:
    from app.main import create_app

    # https, so the client sends back the Secure cookie.
    transport = ASGITransport(app=create_app())
    async with AsyncClient(
        transport=transport, base_url="https://test", headers={"Origin": ORIGIN}
    ) as http:
        yield http

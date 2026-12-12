import os
import uuid
from collections.abc import AsyncIterator, Iterator

import pytest
from httpx import ASGITransport, AsyncClient
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import HealthcheckWaitStrategy

from app.core.config import get_settings

MONGO_IMAGE = "mongodb/mongodb-atlas-local:8"
ORIGIN = "http://localhost:5173"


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
def test_env(mongodb_uri: str) -> Iterator[None]:
    values = {
        "ENVIRONMENT": "test",
        "MONGODB_URI": mongodb_uri,
        "MONGODB_DB": f"test_{uuid.uuid4().hex[:8]}",
        "SESSION_SECRET": "test-session-secret-" + "s" * 32,
        "PASSWORD_PEPPER": "test-password-pepper-" + "p" * 32,
        "ALLOWED_ORIGINS": f'["{ORIGIN}"]',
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
    from app.core.db import DOCUMENT_MODELS, init_db

    client = await init_db(get_settings())
    yield
    await client.drop_database(get_settings().mongodb_db)
    await client.close()
    assert DOCUMENT_MODELS


@pytest.fixture(autouse=True)
async def clean_database(request: pytest.FixtureRequest) -> AsyncIterator[None]:
    yield
    if "database" in request.fixturenames:
        from app.core.db import DOCUMENT_MODELS

        for model in DOCUMENT_MODELS:
            await model.get_pymongo_collection().delete_many({})


@pytest.fixture
async def client(database: None) -> AsyncIterator[AsyncClient]:
    from app.main import create_app

    # https, so the client sends back the Secure cookie.
    transport = ASGITransport(app=create_app())
    async with AsyncClient(
        transport=transport, base_url="https://test", headers={"Origin": ORIGIN}
    ) as http:
        yield http

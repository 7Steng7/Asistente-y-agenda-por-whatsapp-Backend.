import asyncio
import json

import pytest
from httpx import AsyncClient
from httpx_ws import WebSocketDisconnect, aconnect_ws
from httpx_ws.transport import ASGIWebSocketTransport

from app.main import create_app
from app.modules.auth.dependencies import SESSION_COOKIE
from tests.conftest import ORIGIN
from tests.factories import PASSWORD, customer_writes, make_company_with_owner

URL = "https://test/api/v1/ws/panel"
LOGIN = {"email": "laura@example.com", "password": PASSWORD}

pytestmark = pytest.mark.usefixtures("database")


def socket_client() -> AsyncClient:
    """Opened inside each test: its task group must start and end in the same task."""
    return AsyncClient(
        transport=ASGIWebSocketTransport(create_app()),
        base_url="https://test",
        headers={"Origin": ORIGIN},
    )


async def close_code(client: AsyncClient, **kwargs) -> int:
    """httpx-ws reports the close inside an exception group."""
    codes: list[int] = []
    try:
        async with aconnect_ws(URL, client, **kwargs) as ws:
            await ws.receive_text()
    except* WebSocketDisconnect as group:
        codes = [error.code for error in group.exceptions]
    assert codes, "the socket stayed open"
    return codes[0]


async def test_panel_receives_its_own_company_events():
    clinic, _ = await make_company_with_owner()
    vet, _ = await make_company_with_owner(business="Veterinaria Dos", email="vet@example.com")
    async with socket_client() as client:
        await client.post("/api/v1/auth/login", json=LOGIN)
        async with aconnect_ws(URL, client) as ws:
            assert json.loads(await ws.receive_text()) == {"type": "ready"}
            await customer_writes(vet, "Otro negocio")
            incoming = await customer_writes(clinic, "Hola")
            event = json.loads(await asyncio.wait_for(ws.receive_text(), 3))
    assert event == {"type": "message.created", "conversation_id": str(incoming.conversation.id)}


async def test_panel_socket_requires_a_session():
    async with socket_client() as client:
        assert await close_code(client) == 4401
        client.cookies.set(SESSION_COOKIE, "forged", domain="test")
        assert await close_code(client) == 4401


async def test_panel_socket_rejects_other_origins():
    await make_company_with_owner()
    async with socket_client() as client:
        await client.post("/api/v1/auth/login", json=LOGIN)
        assert await close_code(client, headers={"Origin": "https://evil.example"}) == 4403

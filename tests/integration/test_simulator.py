from httpx import AsyncClient

from app.core.config import get_settings
from app.main import create_app
from tests.factories import PASSWORD, make_company_with_owner


async def login(client: AsyncClient):
    company, _owner = await make_company_with_owner()
    await client.post(
        "/api/v1/auth/login", json={"email": "laura@example.com", "password": PASSWORD}
    )
    return company


async def test_simulator_talks_to_the_assistant_of_the_logged_in_business(
    client: AsyncClient, jobs
):
    company = await login(client)

    sent = await client.post(
        "/api/v1/simulator/messages", json={"content": "Quiero una cita el jueves"}
    )
    assert sent.status_code == 201
    conversation_id = sent.json()["conversation_id"]
    assert jobs.named("reply_to_customer") == [
        {"company_id": str(company.id), "conversation_id": conversation_id}
    ]

    again = await client.post("/api/v1/simulator/messages", json={"content": "A las 9"})
    assert again.json()["conversation_id"] == conversation_id

    chat = (await client.get("/api/v1/simulator/conversation")).json()
    assert chat["conversation_id"] == conversation_id
    assert [m["content"] for m in chat["messages"]] == ["Quiero una cita el jueves", "A las 9"]
    assert all("trace" in m for m in chat["messages"])

    listing = (await client.get("/api/v1/conversations")).json()["items"]
    assert [c["id"] for c in listing] == [conversation_id]

    assert (await client.post("/api/v1/simulator/reset")).status_code == 204
    fresh = await client.post("/api/v1/simulator/messages", json={"content": "Hola"})
    assert fresh.json()["conversation_id"] != conversation_id


async def test_simulator_is_not_available_in_production(test_env, monkeypatch):
    monkeypatch.setattr(get_settings(), "environment", "production")
    paths = create_app().openapi()["paths"]
    assert not any("simulator" in path for path in paths)

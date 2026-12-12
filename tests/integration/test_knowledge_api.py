import pytest
from httpx import AsyncClient

from tests.conftest import ORIGIN
from tests.factories import PASSWORD, make_company_with_owner

pytestmark = pytest.mark.usefixtures("database")


async def login(client: AsyncClient) -> None:
    await make_company_with_owner()
    await client.post(
        "/api/v1/auth/login",
        json={"email": "laura@example.com", "password": PASSWORD},
        headers={"Origin": ORIGIN},
    )


async def test_create_list_and_delete(client: AsyncClient, jobs):
    await login(client)

    created = await client.post(
        "/api/v1/knowledge",
        json={"title": "Parqueadero", "content": "Hay parqueadero gratuito en el sótano."},
    )
    assert created.status_code == 201
    entry = created.json()
    assert entry["status"] == "pending"
    assert entry["title"] == "Parqueadero"

    page = (await client.get("/api/v1/knowledge")).json()
    assert [item["id"] for item in page["items"]] == [entry["id"]]
    assert page["next_cursor"] is None
    assert "content" in page["items"][0]

    assert (await client.delete(f"/api/v1/knowledge/{entry['id']}")).status_code == 204
    assert (await client.get("/api/v1/knowledge")).json()["items"] == []


@pytest.mark.parametrize(
    "body",
    [
        {"title": "", "content": "algo"},
        {"title": "Título", "content": "   "},
        {"title": "x" * 121, "content": "algo"},
        {"title": "Título", "content": "x" * 20_001},
    ],
)
async def test_rejects_invalid_entries(client: AsyncClient, body):
    await login(client)

    response = await client.post("/api/v1/knowledge", json=body)

    assert response.status_code == 422


async def test_deleting_an_unknown_entry_is_404(client: AsyncClient):
    await login(client)

    response = await client.delete("/api/v1/knowledge/507f1f77bcf86cd799439011")

    assert response.status_code == 404

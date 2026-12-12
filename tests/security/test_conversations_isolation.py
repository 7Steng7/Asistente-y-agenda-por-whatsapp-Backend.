from httpx import AsyncClient

from tests.factories import PASSWORD, customer_writes, make_company_with_owner


async def test_a_business_cannot_read_or_change_another_business_conversations(client: AsyncClient):
    clinic, _ = await make_company_with_owner()
    vet, _ = await make_company_with_owner(business="Veterinaria Dos", email="vet@example.com")
    foreign = str((await customer_writes(vet, "Mi perro está enfermo")).conversation.id)
    await customer_writes(clinic, "Hola clínica")

    await client.post(
        "/api/v1/auth/login", json={"email": "laura@example.com", "password": PASSWORD}
    )

    listing = (await client.get("/api/v1/conversations")).json()["items"]
    assert [c["last_message"]["content"] for c in listing] == ["Hola clínica"]
    assert (await client.get("/api/v1/conversations", params={"q": "perro"})).json()["items"] == []

    assert (await client.get(f"/api/v1/conversations/{foreign}")).status_code == 404
    assert (await client.get(f"/api/v1/conversations/{foreign}/messages")).status_code == 404
    for action in ["takeover", "release", "close"]:
        assert (await client.post(f"/api/v1/conversations/{foreign}/{action}")).status_code == 404
    reply = await client.post(f"/api/v1/conversations/{foreign}/messages", json={"content": "hola"})
    assert reply.status_code == 404

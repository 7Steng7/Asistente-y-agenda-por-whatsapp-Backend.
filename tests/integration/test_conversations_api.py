from httpx import AsyncClient

from tests.factories import PASSWORD, customer_writes, make_company_with_owner


async def logged_in(client: AsyncClient):
    company, owner = await make_company_with_owner()
    await client.post(
        "/api/v1/auth/login", json={"email": "laura@example.com", "password": PASSWORD}
    )
    return company, owner


async def test_inbox_flow_matches_the_panel_contract(client: AsyncClient):
    company, owner = await logged_in(client)
    incoming = await customer_writes(company)
    cid = str(incoming.conversation.id)

    listing = (await client.get("/api/v1/conversations")).json()
    assert listing["next_cursor"] is None
    item = listing["items"][0]
    assert item["id"] == cid
    assert item["contact"] == {
        "id": item["contact"]["id"],
        "name": "Andrea Gómez",
        "phone": "+57 310 *** 2290",
    }
    assert item["status"] == "bot" and item["assigned_to"] is None and item["outcome"] is None
    assert item["last_message"]["content"] == "Hola, ¿cuánto cuesta una limpieza?"

    assert (await client.get("/api/v1/conversations/counts")).json() == {"human": 0}
    assert (await client.post(f"/api/v1/conversations/{cid}/takeover")).status_code == 204
    assert (await client.get("/api/v1/conversations/counts")).json() == {"human": 1}

    detail = (await client.get(f"/api/v1/conversations/{cid}")).json()
    assert detail["assigned_to"] == {"id": str(owner.id), "name": "Laura Méndez"}
    assert set(detail["profile"]) == {
        "customer_since",
        "next_appointment",
        "conversation_count",
        "attended_appointment_count",
        "data_consent_at",
        "retention_days",
    }

    sent = await client.post(
        f"/api/v1/conversations/{cid}/messages", json={"content": "Hola Andrea"}
    )
    assert sent.status_code == 201
    assert sent.json()["author"] == "human"

    messages = (await client.get(f"/api/v1/conversations/{cid}/messages")).json()["items"]
    assert [m["author"] for m in messages] == ["human", "system", "customer"]
    assert set(messages[0]) == {
        "id",
        "author",
        "author_name",
        "content",
        "created_at",
        "source",
        "unanswered",
        "delivery_status",
    }

    assert (await client.post(f"/api/v1/conversations/{cid}/release")).status_code == 204
    assert (await client.post(f"/api/v1/conversations/{cid}/close")).status_code == 204
    closed = (await client.get("/api/v1/conversations", params={"status": "closed"})).json()[
        "items"
    ]
    assert [c["id"] for c in closed] == [cid]


async def test_reply_validation(client: AsyncClient):
    company, _ = await logged_in(client)
    cid = str((await customer_writes(company)).conversation.id)
    await client.post(f"/api/v1/conversations/{cid}/takeover")
    assert (
        await client.post(f"/api/v1/conversations/{cid}/messages", json={"content": "   "})
    ).status_code == 422
    too_long = {"content": "x" * 4097}
    assert (
        await client.post(f"/api/v1/conversations/{cid}/messages", json=too_long)
    ).status_code == 422


async def test_bad_ids_and_cursors_are_client_errors(client: AsyncClient):
    await logged_in(client)
    assert (await client.get("/api/v1/conversations/not-an-id")).status_code == 422
    assert (await client.get("/api/v1/conversations/507f1f77bcf86cd799439011")).status_code == 404
    assert (
        await client.get("/api/v1/conversations", params={"cursor": "garbage"})
    ).status_code == 400

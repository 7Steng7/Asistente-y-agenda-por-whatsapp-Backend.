from datetime import UTC, datetime, timedelta

from httpx import AsyncClient

from app.core.config import get_settings
from app.core.security import encode_session_token, hash_session_id
from app.modules.auth import service
from app.modules.auth.dependencies import SESSION_COOKIE
from app.modules.auth.models import Session
from tests.factories import PASSWORD, make_company_with_owner


async def test_unsafe_requests_from_other_origins_are_rejected(client: AsyncClient):
    await make_company_with_owner()
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "laura@example.com", "password": PASSWORD},
        headers={"Origin": "https://evil.example"},
    )
    assert response.status_code == 403
    assert "set-cookie" not in response.headers


async def test_a_session_never_crosses_into_another_company(client: AsyncClient):
    """Even with a session row pointing at the wrong company, the user is not resolved."""
    await make_company_with_owner()
    other_company, _ = await make_company_with_owner(
        business="Veterinaria Dos", email="otro@example.com"
    )
    result = await service.login("laura@example.com", PASSWORD)
    await Session.find_one(Session.token_hash == hash_session_id(result.session_id)).set(
        {Session.company_id: other_company.id}
    )
    token = encode_session_token(
        result.session_id,
        issued_at=datetime.now(UTC),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        secret=get_settings().session_secret.get_secret_value(),
    )
    client.cookies.set(SESSION_COOKIE, token, domain="test")
    assert (await client.get("/api/v1/auth/session")).status_code == 401


async def test_validation_errors_do_not_echo_passwords(client: AsyncClient):
    response = await client.post("/api/v1/auth/login", json={"password": "my secret value"})
    assert response.status_code == 422
    assert "my secret value" not in response.text


async def test_login_is_limited_per_email_with_retry_after(client: AsyncClient):
    await make_company_with_owner()
    body = {"email": "laura@example.com", "password": "otra frase larga cualquiera"}
    statuses = [(await client.post("/api/v1/auth/login", json=body)).status_code for _ in range(11)]
    assert statuses == [401] * 10 + [429]

    response = await client.post("/api/v1/auth/login", json={**body, "password": PASSWORD})
    assert response.status_code == 429, "the right password does not skip the limit"
    assert int(response.headers["retry-after"]) > 0
    assert response.headers["content-type"] == "application/problem+json"

from httpx import AsyncClient

from app.modules.auth.dependencies import SESSION_COOKIE
from tests.factories import PASSWORD, make_company_with_owner


async def login(client: AsyncClient, email: str = "laura@example.com", password: str = PASSWORD):
    return await client.post("/api/v1/auth/login", json={"email": email, "password": password})


async def test_login_sets_a_protected_cookie_and_returns_the_session(client: AsyncClient):
    company, owner = await make_company_with_owner()

    response = await login(client)

    assert response.status_code == 200
    assert response.json() == {
        "user": {
            "id": str(owner.id),
            "name": "Laura Méndez",
            "email": "laura@example.com",
            "role": "owner",
        },
        "company": {
            "id": str(company.id),
            "name": "Clínica Dental Ejemplo",
            "timezone": "America/Bogota",
        },
    }
    cookie = response.headers["set-cookie"].lower()
    for flag in ["httponly", "secure", "samesite=lax", "path=/", "max-age=14400"]:
        assert flag in cookie
    assert "token" not in response.text


async def test_session_endpoint_restores_the_session(client: AsyncClient):
    await make_company_with_owner()
    await login(client)

    response = await client.get("/api/v1/auth/session")

    assert response.status_code == 200
    assert response.json()["user"]["email"] == "laura@example.com"


async def test_wrong_credentials_return_401_without_a_cookie(client: AsyncClient):
    await make_company_with_owner()
    response = await login(client, password="otra frase larga cualquiera")
    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"
    assert "set-cookie" not in response.headers


async def test_requests_without_a_valid_cookie_get_401(client: AsyncClient):
    assert (await client.get("/api/v1/auth/session")).status_code == 401
    client.cookies.set(SESSION_COOKIE, "forged", domain="test")
    assert (await client.get("/api/v1/auth/session")).status_code == 401


async def test_logout_revokes_the_session_and_clears_the_cookie(client: AsyncClient):
    await make_company_with_owner()
    await login(client)
    stolen = client.cookies.get(SESSION_COOKIE)

    response = await client.post("/api/v1/auth/logout")

    assert response.status_code == 204
    assert "max-age=0" in response.headers["set-cookie"].lower()
    client.cookies.set(SESSION_COOKIE, stolen, domain="test")
    assert (await client.get("/api/v1/auth/session")).status_code == 401


async def test_health_is_public(client: AsyncClient):
    assert (await client.get("/api/v1/health")).json() == {"status": "ok"}

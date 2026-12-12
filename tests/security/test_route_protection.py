import re

from httpx import AsyncClient

# Every other route must require a session (ADR 0015).
PUBLIC_ROUTES = {
    ("GET", "/api/v1/health"),
    ("POST", "/api/v1/auth/login"),
}
ANY_ID = "507f1f77bcf86cd799439011"


async def test_every_private_route_rejects_requests_without_a_session(client: AsyncClient):
    """Calls every route in the OpenAPI schema, so a new endpoint cannot be left open."""
    schema = (await client.get("/api/openapi.json")).json()
    routes = {
        (method.upper(), path)
        for path, operations in schema["paths"].items()
        for method in operations
    }
    assert PUBLIC_ROUTES <= routes, "a public route was renamed or removed"

    open_routes = []
    for method, path in sorted(routes - PUBLIC_ROUTES):
        url = re.sub(r"\{[^}]+\}", ANY_ID, path)
        response = await client.request(method, url, json={})
        if response.status_code != 401:
            open_routes.append((method, path, response.status_code))
    assert open_routes == []

    for method, path in PUBLIC_ROUTES:
        assert (await client.request(method, path, json={})).status_code != 401

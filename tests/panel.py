"""Logged-in panel clients for API tests."""

from contextlib import asynccontextmanager

from httpx import ASGITransport, AsyncClient

from app.main import create_app
from tests.conftest import ORIGIN


@asynccontextmanager
async def logged_in(email: str, password: str):
    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="https://test",
        headers={"Origin": ORIGIN},
    ) as http:
        response = await http.post(
            "/api/v1/auth/login", json={"email": email, "password": password}
        )
        assert response.status_code == 200, response.text
        yield http

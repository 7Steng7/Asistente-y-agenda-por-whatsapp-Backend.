from typing import Annotated

from fastapi import APIRouter, Depends
from httpx import ASGITransport, AsyncClient

from app.main import create_app
from app.modules.auth import service
from app.modules.auth.dependencies import require_role
from app.modules.auth.schemas import CurrentUser
from tests.conftest import ORIGIN
from tests.factories import PASSWORD, make_company_with_owner

probe = APIRouter()


@probe.get("/api/v1/owner-only")
async def owner_only(user: Annotated[CurrentUser, Depends(require_role("owner"))]) -> dict:
    return {"role": user.role}


async def test_require_role_lets_owners_in_and_keeps_reception_out(database):
    company, _ = await make_company_with_owner()
    await service.create_user(
        company.id,
        email="camila@example.com",
        name="Camila Rojas",
        role="reception",
        password="otra frase larga para recepción",
    )
    app = create_app()
    app.include_router(probe)

    async def get_as(email: str, password: str) -> int:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="https://test", headers={"Origin": ORIGIN}
        ) as http:
            await http.post("/api/v1/auth/login", json={"email": email, "password": password})
            return (await http.get("/api/v1/owner-only")).status_code

    assert await get_as("laura@example.com", PASSWORD) == 200
    assert await get_as("camila@example.com", "otra frase larga para recepción") == 403

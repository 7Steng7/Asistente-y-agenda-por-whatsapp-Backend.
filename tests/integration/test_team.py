from datetime import timedelta
from urllib.parse import urlparse

import pytest
from httpx import AsyncClient

from app.core.clock import utcnow
from app.modules.auth.models import User
from app.modules.companies.models import Invitation
from tests.factories import PASSWORD, RECEPTION_PASSWORD, make_company_with_owner, make_reception
from tests.panel import logged_in

pytestmark = pytest.mark.usefixtures("database")

OWNER = ("laura@example.com", PASSWORD)
NEW_PASSWORD = "caminata larga por el bosque nublado"


async def invite(http: AsyncClient, email="diego@example.com", role="reception") -> str:
    response = await http.post(
        "/api/v1/team/invitations", json={"email": email, "name": "Diego Ruiz", "role": role}
    )
    assert response.status_code == 201, response.text
    link = response.json()["link"]
    return urlparse(link).fragment.removeprefix("token=")


async def test_invitation_link_creates_the_account(client: AsyncClient):
    company, _ = await make_company_with_owner()
    async with logged_in(*OWNER) as http:
        token = await invite(http)
        team = (await http.get("/api/v1/team")).json()

    assert [i["email"] for i in team["invitations"]] == ["diego@example.com"]
    assert "token" not in str(team)
    stored = await Invitation.find_one(Invitation.email == "diego@example.com")
    assert token not in stored.model_dump_json()  # only the hash is stored

    accepted = await client.post(
        "/api/v1/auth/invitations/accept", json={"token": token, "password": NEW_PASSWORD}
    )
    assert accepted.status_code == 201
    user = await User.find_one(User.email == "diego@example.com")
    assert user.company_id == company.id
    assert user.role == "reception"
    async with logged_in("diego@example.com", NEW_PASSWORD) as http:
        assert (await http.get("/api/v1/auth/session")).status_code == 200

    again = await client.post(
        "/api/v1/auth/invitations/accept", json={"token": token, "password": NEW_PASSWORD}
    )
    assert again.status_code == 404


async def test_expired_or_revoked_invitations_do_not_work(client: AsyncClient):
    await make_company_with_owner()
    async with logged_in(*OWNER) as http:
        expired = await invite(http, "a@example.com")
        revoked = await invite(http, "b@example.com")
        team = (await http.get("/api/v1/team")).json()
        b_id = next(i["id"] for i in team["invitations"] if i["email"] == "b@example.com")
        assert (await http.delete(f"/api/v1/team/invitations/{b_id}")).status_code == 204
    await Invitation.find(Invitation.email == "a@example.com").update(
        {"$set": {"expires_at": utcnow() - timedelta(minutes=1)}}
    )

    for token in (expired, revoked, "made-up-token"):
        response = await client.post(
            "/api/v1/auth/invitations/accept", json={"token": token, "password": NEW_PASSWORD}
        )
        assert response.status_code == 404


async def test_weak_password_keeps_the_invitation_usable(client: AsyncClient):
    await make_company_with_owner()
    async with logged_in(*OWNER) as http:
        token = await invite(http)

    weak = await client.post(
        "/api/v1/auth/invitations/accept", json={"token": token, "password": "corta"}
    )
    assert weak.status_code == 422
    ok = await client.post(
        "/api/v1/auth/invitations/accept", json={"token": token, "password": NEW_PASSWORD}
    )
    assert ok.status_code == 201


async def test_cannot_invite_an_email_that_has_an_account():
    company, _ = await make_company_with_owner()
    await make_reception(company)
    async with logged_in(*OWNER) as http:
        response = await http.post(
            "/api/v1/team/invitations",
            json={"email": "Camila@Example.com", "name": "Camila", "role": "reception"},
        )

    assert response.status_code == 409


async def test_reception_cannot_manage_the_team():
    company, _ = await make_company_with_owner()
    await make_reception(company)
    async with logged_in("camila@example.com", RECEPTION_PASSWORD) as http:
        assert (await http.get("/api/v1/team")).status_code == 403
        response = await http.post(
            "/api/v1/team/invitations",
            json={"email": "x@example.com", "name": "X", "role": "owner"},
        )
        assert response.status_code == 403


async def test_deactivated_members_lose_access_at_once():
    company, _ = await make_company_with_owner()
    reception = await make_reception(company)
    async with logged_in("camila@example.com", RECEPTION_PASSWORD) as camila:
        async with logged_in(*OWNER) as http:
            response = await http.patch(
                f"/api/v1/team/members/{reception.id}", json={"is_active": False}
            )
            assert response.status_code == 200
            assert response.json()["is_active"] is False

        assert (await camila.get("/api/v1/auth/session")).status_code == 401


async def test_owner_can_change_a_member_role():
    company, _ = await make_company_with_owner()
    reception = await make_reception(company)
    async with logged_in(*OWNER) as http:
        response = await http.patch(f"/api/v1/team/members/{reception.id}", json={"role": "owner"})

    assert response.json()["role"] == "owner"


async def test_the_last_owner_cannot_leave(client):
    _, owner = await make_company_with_owner()
    async with logged_in(*OWNER) as http:
        demote = await http.patch(f"/api/v1/team/members/{owner.id}", json={"role": "reception"})
        deactivate = await http.patch(f"/api/v1/team/members/{owner.id}", json={"is_active": False})

    assert demote.status_code == 409
    assert deactivate.status_code == 409


async def test_cannot_change_another_business_member():
    await make_company_with_owner("Clínica", "laura@example.com")
    salon, _ = await make_company_with_owner("Peluquería", "sofia@example.com")
    stranger = await make_reception(salon, "pedro@example.com")
    async with logged_in(*OWNER) as http:
        response = await http.patch(
            f"/api/v1/team/members/{stranger.id}", json={"is_active": False}
        )

    assert response.status_code == 404

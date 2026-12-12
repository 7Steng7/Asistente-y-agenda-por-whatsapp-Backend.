from datetime import UTC, datetime, timedelta

import pytest

from app.core.errors import Conflict, InvalidCredentials, Unauthorized, WeakPassword
from app.core.security import hash_session_id
from app.modules.auth import service
from app.modules.auth.models import Session, User
from tests.factories import PASSWORD, make_company_with_owner

pytestmark = pytest.mark.usefixtures("database")


async def test_login_creates_a_session_bound_to_the_user_company():
    company, owner = await make_company_with_owner()

    result = await service.login("  LAURA@example.com ", PASSWORD)

    assert result.user.id == owner.id
    assert result.company.id == company.id
    session = await Session.find_one(Session.token_hash == hash_session_id(result.session_id))
    assert session is not None
    assert session.company_id == company.id
    assert session.expires_at - session.created_at == timedelta(hours=4)
    assert await Session.find_one(Session.token_hash == result.session_id) is None


async def test_each_login_gets_a_new_session():
    await make_company_with_owner()
    first = await service.login("laura@example.com", PASSWORD)
    second = await service.login("laura@example.com", PASSWORD)
    assert first.session_id != second.session_id


@pytest.mark.parametrize(
    ("email", "password"),
    [("laura@example.com", "otra frase larga cualquiera"), ("nadie@example.com", PASSWORD)],
)
async def test_wrong_email_or_password_give_the_same_error(email, password):
    await make_company_with_owner()
    with pytest.raises(InvalidCredentials):
        await service.login(email, password)


async def test_inactive_users_cannot_log_in():
    _, owner = await make_company_with_owner()
    await owner.set({User.is_active: False})
    with pytest.raises(InvalidCredentials):
        await service.login("laura@example.com", PASSWORD)


async def test_resolves_an_active_session():
    company, owner = await make_company_with_owner()
    result = await service.login("laura@example.com", PASSWORD)

    current = await service.resolve_session(result.session_id)

    assert (current.user_id, current.company_id, current.role) == (owner.id, company.id, "owner")


async def test_expired_sessions_are_rejected_even_before_the_ttl_index_runs():
    await make_company_with_owner()
    result = await service.login("laura@example.com", PASSWORD)
    await Session.find_one(Session.token_hash == hash_session_id(result.session_id)).set(
        {Session.expires_at: datetime.now(UTC) - timedelta(seconds=1)}
    )
    with pytest.raises(Unauthorized):
        await service.resolve_session(result.session_id)


async def test_logout_and_revocation_end_sessions_immediately():
    company, owner = await make_company_with_owner()
    first = await service.login("laura@example.com", PASSWORD)
    second = await service.login("laura@example.com", PASSWORD)

    await service.logout(await service.resolve_session(first.session_id))
    with pytest.raises(Unauthorized):
        await service.resolve_session(first.session_id)
    await service.resolve_session(second.session_id)

    await service.revoke_user_sessions(company.id, owner.id)
    with pytest.raises(Unauthorized):
        await service.resolve_session(second.session_id)


async def test_a_deactivated_user_loses_access_at_once():
    _, owner = await make_company_with_owner()
    result = await service.login("laura@example.com", PASSWORD)
    await owner.set({User.is_active: False})
    with pytest.raises(Unauthorized):
        await service.resolve_session(result.session_id)


async def test_emails_are_unique_across_companies():
    await make_company_with_owner(business="Clínica Uno")
    with pytest.raises(Conflict):
        await make_company_with_owner(business="Veterinaria Dos")


async def test_new_users_must_follow_the_password_policy():
    company, _ = await make_company_with_owner()
    with pytest.raises(WeakPassword):
        await service.create_user(
            company.id,
            email="camila@example.com",
            name="Camila Rojas",
            role="reception",
            password="Clínica Dental Ejemplo 2026",
        )

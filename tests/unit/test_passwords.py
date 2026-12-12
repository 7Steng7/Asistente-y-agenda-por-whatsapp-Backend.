import pytest

from app.core.errors import WeakPassword
from app.core.security import (
    check_password_policy,
    hash_password,
    needs_rehash,
    verify_password,
)

PEPPER = "p" * 48
GOOD = "lluvia de verano en la montaña"


def test_accepts_a_long_passphrase_without_symbols_or_capitals():
    check_password_policy(GOOD, context=[])


@pytest.mark.parametrize("password", ["catorce letras", ("lluvia de verano " * 8)[:129]])
def test_rejects_lengths_outside_15_to_128(password):
    with pytest.raises(WeakPassword):
        check_password_policy(password, context=[])


def test_accepts_the_limits():
    check_password_policy("quince  letras!", context=[])
    check_password_policy(("lluvia de verano " * 8)[:128], context=[])


def test_counts_characters_not_bytes():
    check_password_policy("ñandú en el páramo", context=[])


def test_rejects_control_characters():
    with pytest.raises(WeakPassword):
        check_password_policy("una frase larga\x00con nulo", context=[])


@pytest.mark.parametrize(
    "password",
    [
        "aaaaaaaaaaaaaaaa",
        "abcabcabcabcabcabc",
        "123456789012345",
        "qwertyuiopasdfghj",
        "passwordpassword",
    ],
)
def test_rejects_predictable_passwords(password):
    with pytest.raises(WeakPassword):
        check_password_policy(password, context=[])


def test_rejects_passwords_with_personal_or_business_data():
    context = ["laura.mendez@example.com", "Laura Méndez", "Clínica Dental Ejemplo"]
    for password in [
        "laura.mendez segura 2026",
        "ClinicaDental Ejemplo 2026!",
        "clínica dental ejemplo",
    ]:
        with pytest.raises(WeakPassword):
            check_password_policy(password, context=context)


def test_hash_verifies_only_the_same_password_and_pepper():
    hashed = hash_password(GOOD, PEPPER)
    assert hashed.startswith("$argon2id$")
    assert GOOD not in hashed
    assert verify_password(hashed, GOOD, PEPPER)
    assert not verify_password(hashed, GOOD + " ", PEPPER)
    assert not verify_password(hashed, GOOD, "q" * 48)


def test_equivalent_unicode_forms_match():
    composed, decomposed = "montaña " * 2, "montaña " * 2
    assert verify_password(hash_password(composed, PEPPER), decomposed, PEPPER)


def test_garbage_hash_does_not_raise():
    assert not verify_password("not-a-hash", GOOD, PEPPER)


def test_fresh_hash_does_not_need_rehash():
    assert not needs_rehash(hash_password(GOOD, PEPPER))

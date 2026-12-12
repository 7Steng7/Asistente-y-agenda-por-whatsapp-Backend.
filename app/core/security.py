"""Passwords (ADR 0016) and session tokens (ADR 0015). Pure functions, no database."""

import hashlib
import hmac
import re
import secrets
import unicodedata
from collections.abc import Iterable
from datetime import datetime
from functools import cache

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import get_settings
from app.core.errors import Unauthorized, WeakPassword

# --- Passwords -------------------------------------------------------------------------------

# Length and no control characters. Composition rules are left out on purpose (NIST SP 800-63B).
PASSWORD_PATTERN = re.compile(r"[^\x00-\x1F\x7F]{15,128}")

_SEQUENCES = ("0123456789", "abcdefghijklmnopqrstuvwxyz", "qwertyuiopasdfghjklzxcvbnm")
_COMMON = frozenset(
    {
        "passwordpassword",
        "contraseñacontraseña",
        "iloveyouiloveyou",
        "password1234567",
        "contraseña12345",
        "123456789abcdef",
    }
)
_MIN_DISTINCT_CHARACTERS = 5
_MIN_CONTEXT_WORD = 4

_hasher = PasswordHasher()  # Argon2id with the RFC 9106 recommended parameters


def _normalize(password: str) -> str:
    return unicodedata.normalize("NFKC", password)


def _fold(text: str) -> str:
    """Lowercase, without accents, spaces or punctuation, to compare against known words."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if char.isalnum())


def check_password_policy(password: str, *, context: Iterable[str]) -> None:
    """Raises WeakPassword. `context`: email, names and business name of the person."""
    password = _normalize(password)
    if not PASSWORD_PATTERN.fullmatch(password):
        raise WeakPassword("La contraseña debe tener entre 15 y 128 caracteres.")

    folded = _fold(password)
    is_sequence = any(folded in sequence * 3 for sequence in _SEQUENCES)
    if (
        len(set(folded)) < _MIN_DISTINCT_CHARACTERS
        or re.fullmatch(r"(.{1,6})\1+", folded)
        or is_sequence
        or folded in _COMMON
    ):
        raise WeakPassword("La contraseña es demasiado fácil de adivinar.")

    for value in context:
        words = [value.split("@")[0], value] if "@" in value else [value]
        if any(len(word) >= _MIN_CONTEXT_WORD and word in folded for word in map(_fold, words)):
            raise WeakPassword(
                "La contraseña no puede incluir tu correo, tu nombre ni el del negocio."
            )


def _peppered(password: str, pepper: str) -> str:
    return hmac.new(pepper.encode(), _normalize(password).encode(), hashlib.sha256).hexdigest()


def hash_password(password: str, pepper: str) -> str:
    return _hasher.hash(_peppered(password, pepper))


def verify_password(password_hash: str, password: str, pepper: str) -> bool:
    try:
        return _hasher.verify(password_hash, _peppered(password, pepper))
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


@cache
def _dummy_hash() -> str:
    return _hasher.hash(secrets.token_hex(16))


def spend_password_check_time(password: str, pepper: str) -> None:
    """Same work as a real check, so an unknown email takes as long as a wrong password."""
    verify_password(_dummy_hash(), password, pepper)


# --- Session tokens --------------------------------------------------------------------------

_ALGORITHM = "HS256"


def new_session_id() -> str:
    return secrets.token_urlsafe(32)  # 256 bits


def hash_session_id(session_id: str) -> str:
    """Only this hash is stored: a copy of the database does not give working sessions."""
    return hashlib.sha256(session_id.encode()).hexdigest()


def encode_session_token(
    session_id: str, *, issued_at: datetime, expires_at: datetime, secret: str
) -> str:
    claims = {"sid": session_id, "iat": issued_at, "exp": expires_at}
    return jwt.encode(claims, secret, algorithm=_ALGORITHM)


def decode_session_token(token: str, secret: str) -> str:
    """Returns the session id. Raises Unauthorized for a bad signature, algorithm or expiry."""
    try:
        claims = jwt.decode(
            token, secret, algorithms=[_ALGORITHM], options={"require": ["sid", "iat", "exp"]}
        )
    except jwt.PyJWTError as exc:
        raise Unauthorized from exc
    session_id = claims["sid"]
    if not isinstance(session_id, str) or not session_id:
        raise Unauthorized
    return session_id


# --- Origins ---------------------------------------------------------------------------------


def is_allowed_origin(origin: str) -> bool:
    """CSRF and cross-site WebSocket protection (ADR 0015)."""
    return origin in get_settings().allowed_origins

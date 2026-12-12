from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.errors import Unauthorized
from app.core.security import (
    decode_session_token,
    encode_session_token,
    hash_session_id,
    new_session_id,
)

SECRET = "s" * 48
NOW = datetime.now(UTC)


def token(sid="abc", *, issued=NOW, expires=NOW + timedelta(hours=4), secret=SECRET):
    return encode_session_token(sid, issued_at=issued, expires_at=expires, secret=secret)


def test_round_trip():
    assert decode_session_token(token("abc"), SECRET) == "abc"


def test_session_ids_are_random_and_long():
    ids = {new_session_id() for _ in range(100)}
    assert len(ids) == 100
    assert all(len(i) >= 43 for i in ids)


def test_stored_hash_is_not_the_id():
    sid = new_session_id()
    assert hash_session_id(sid) != sid
    assert hash_session_id(sid) == hash_session_id(sid)


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param(token(secret="o" * 48), id="other secret"),
        pytest.param(token(expires=NOW - timedelta(seconds=1)), id="expired"),
        pytest.param(token()[:-2] + "xx", id="tampered signature"),
        pytest.param(
            jwt.encode({"sid": "abc", "iat": NOW, "exp": NOW + timedelta(hours=1)}, None, "none"),
            id="alg none",
        ),
        pytest.param(jwt.encode({"sid": "abc", "iat": NOW}, SECRET, "HS256"), id="no exp"),
        pytest.param(
            jwt.encode({"iat": NOW, "exp": NOW + timedelta(hours=1)}, SECRET, "HS256"), id="no sid"
        ),
        pytest.param(
            jwt.encode({"sid": 5, "iat": NOW, "exp": NOW + timedelta(hours=1)}, SECRET, "HS256"),
            id="sid not text",
        ),
        pytest.param("not-a-jwt", id="garbage"),
    ],
)
def test_rejects_invalid_tokens(bad):
    with pytest.raises(Unauthorized):
        decode_session_token(bad, SECRET)

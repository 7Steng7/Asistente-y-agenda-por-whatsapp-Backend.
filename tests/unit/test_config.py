import pytest
from pydantic import ValidationError

from app.core.config import Settings

VALID = {
    "mongodb_uri": "mongodb://localhost:27017",
    "session_secret": "s" * 48,
    "password_pepper": "p" * 48,
}


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    """Other tests set these variables for the whole run."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


def test_loads_required_values():
    settings = Settings(_env_file=None, **VALID)
    assert settings.mongodb_db == "atiende"
    assert "s" * 48 not in repr(settings)


@pytest.mark.parametrize("missing", list(VALID))
def test_refuses_to_start_without_secrets(missing):
    values = {key: value for key, value in VALID.items() if key != missing}
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)


@pytest.mark.parametrize("field", ["session_secret", "password_pepper"])
def test_rejects_short_secrets(field):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{**VALID, field: "too-short"})


@pytest.mark.parametrize(
    "field", ["whatsapp_app_secret", "whatsapp_verify_token", "whatsapp_access_token"]
)
def test_empty_whatsapp_credentials_count_as_missing(field):
    """An empty app secret would let anyone sign webhook requests."""
    settings = Settings(_env_file=None, **{**VALID, field: "  "})
    assert getattr(settings, field) is None

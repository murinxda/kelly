import pytest
from pydantic import ValidationError

from kelly.settings import Settings


def test_reads_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALPACA_API_KEY", "alpaca-key")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "alpaca-secret")
    monkeypatch.setenv("MISTRAL_API_KEY", "mistral-key")

    settings = Settings(_env_file=None)

    assert settings.alpaca_api_key.get_secret_value() == "alpaca-key"
    assert settings.mistral_api_key.get_secret_value() == "mistral-key"
    assert settings.database_url == "sqlite:///kelly.db"
    assert "alpaca-secret" not in repr(settings)


def test_missing_key_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALPACA_API_KEY", "alpaca-key")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "alpaca-secret")
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)

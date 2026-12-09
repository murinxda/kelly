from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuration read from environment variables, or from a `.env` file."""

    model_config = SettingsConfigDict(env_file=".env")

    alpaca_api_key: SecretStr
    alpaca_secret_key: SecretStr
    mistral_api_key: SecretStr
    database_url: str = "sqlite:///kelly.db"
    # The token the dashboard sends to the API (D-049). Unset on a laptop: the API is open.
    kelly_api_token: SecretStr | None = None

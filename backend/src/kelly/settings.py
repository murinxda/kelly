from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuration read from environment variables, or from a `.env` file."""

    model_config = SettingsConfigDict(env_file=".env")

    alpaca_api_key: SecretStr
    alpaca_secret_key: SecretStr
    mistral_api_key: SecretStr
    database_url: str = "sqlite:///kelly.db"

"""Kelly's settings: what it trades and in which time zone, and what it reads from the
environment (keys, database)."""

from functools import cache
from zoneinfo import ZoneInfo

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Liquid US ETFs and large caps, all easy to borrow so they can be shorted.
# Index and sector ETFs, then single stocks; JPM, LLY and WMT spread the book beyond tech
# (D-057).
UNIVERSE = (
    "SPY",
    "QQQ",
    "XLK",
    "XLF",
    "XLE",
    "XLV",
    "AAPL",
    "MSFT",
    "NVDA",
    "JPM",
    "LLY",
    "WMT",
)

# The market's time zone: sessions, cycle times and "today" are New York's, whatever the
# machine's (from Paris after 18:00 it is already tomorrow locally).
NEW_YORK = ZoneInfo("America/New_York")


class Settings(BaseSettings):
    """Configuration read from environment variables, or from a `.env` file."""

    model_config = SettingsConfigDict(env_file=".env")

    alpaca_api_key: SecretStr
    alpaca_secret_key: SecretStr
    mistral_api_key: SecretStr
    database_url: str = "sqlite:///kelly.db"
    # The token the dashboard sends to the API (D-049). Unset on a laptop: the API is open.
    kelly_api_token: SecretStr | None = None


@cache
def get_settings() -> Settings:
    """The settings, read once per process."""
    return Settings()

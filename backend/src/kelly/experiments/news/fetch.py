"""News articles about Kelly's stocks, from Alpaca's news API (step 13).

Alpaca tags each article with the symbols it is about: over the backtest's window, about
2 to 4 a session for each of the 6 stocks, none for the ETFs (D-063).
"""

from datetime import datetime

from alpaca.data.historical.news import NewsClient
from alpaca.data.models.news import NewsSet
from alpaca.data.requests import NewsRequest
from pydantic import BaseModel

from kelly.settings import Settings


def make_news_client(settings: Settings) -> NewsClient:
    return NewsClient(
        api_key=settings.alpaca_api_key.get_secret_value(),
        secret_key=settings.alpaca_secret_key.get_secret_value(),
    )


class Article(BaseModel):
    """One article for one symbol: an article tagged with two of ours gives two."""

    id: int
    symbol: str
    published: datetime  # when it came out (created_at), not its last update
    headline: str
    summary: str


def get_news(
    client: NewsClient, symbols: tuple[str, ...], start: datetime, end: datetime
) -> list[Article]:
    """The articles published between `start` and `end` about any of `symbols`, oldest
    first. No `limit` in the request: the SDK would stop there instead of reading every
    page."""
    request = NewsRequest(symbols=",".join(symbols), start=start, end=end)
    news = client.get_news(request)
    assert isinstance(news, NewsSet)
    articles = [
        Article(
            id=article.id,
            symbol=symbol,
            published=article.created_at,
            headline=article.headline,
            summary=article.summary,
        )
        for article in news.data.get("news", [])
        for symbol in article.symbols
        if symbol in symbols
    ]
    return sorted(articles, key=lambda a: (a.published, a.symbol))

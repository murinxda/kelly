from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock

from alpaca.data.historical.news import NewsClient
from alpaca.data.models.news import NewsSet

from kelly.experiments.news.fetch import get_news

START = datetime(2026, 12, 8, tzinfo=UTC)
END = datetime(2026, 12, 11, tzinfo=UTC)


def raw_article(id: int, created: str, symbols: list[str]) -> dict[str, Any]:
    return {
        "id": id,
        "headline": f"headline {id}",
        "source": "fiscal.ai",
        "url": None,
        "summary": f"summary {id}",
        "created_at": created,
        "updated_at": "2026-12-10T23:00:00Z",  # later than every creation
        "symbols": symbols,
        "author": "",
        "content": "",
    }


def make_client(articles: list[dict[str, Any]]) -> MagicMock:
    client = MagicMock(spec=NewsClient)
    client.get_news.return_value = NewsSet({"news": articles, "next_page_token": None})
    return client


def test_one_article_per_symbol_of_ours_oldest_first() -> None:
    client = make_client(
        [
            raw_article(2, "2026-12-10T14:31:00Z", ["NVDA"]),
            raw_article(1, "2026-12-09T13:01:00Z", ["NVDA", "NOK", "AAPL"]),
        ]
    )

    articles = get_news(client, ("AAPL", "NVDA"), START, END)

    assert [(a.id, a.symbol) for a in articles] == [
        (1, "AAPL"),
        (1, "NVDA"),
        (2, "NVDA"),
    ]
    first = articles[0]
    assert first.published == datetime(2026, 12, 9, 13, 1, tzinfo=UTC)
    assert (first.headline, first.summary) == ("headline 1", "summary 1")


def test_request_has_no_limit() -> None:
    client = make_client([])

    assert get_news(client, ("AAPL", "NVDA"), START, END) == []

    request = client.get_news.call_args.args[0]
    assert request.symbols == "AAPL,NVDA"
    assert request.start.replace(tzinfo=UTC) == START
    assert request.end.replace(tzinfo=UTC) == END
    # With a limit, the SDK stops reading pages there (the first coverage run lost most
    # articles to it).
    assert request.limit is None

"""How much news Alpaca has for Kelly's universe, before building on it (step 13).

Over the backtest's window (the last 60 sessions, D-028), per symbol: articles tagged with
it, sessions with at least one, and the cycle origins (10:00, 12:00, 15:00 New York) with
at least one article in the 24 hours before them; a sentiment covariate is only useful
where it is not zero. Also the length of headline + summary, to estimate what scoring
every article with Mistral Small 4 would cost. Reads only; no Mistral call.

Run from `backend/`: `uv run python -m kelly.experiments.news.coverage [SYMBOL ...]`
(default: the universe).
"""

import sys
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
from alpaca.data.historical.news import NewsClient
from alpaca.data.models.news import NewsSet
from alpaca.data.requests import NewsRequest

from kelly.data.calendar import session_bar_starts
from kelly.evaluation.backtest import ORIGIN_HOURS
from kelly.execution.broker import make_client
from kelly.settings import NEW_YORK, UNIVERSE, get_settings

SESSIONS = 60  # the backtest's window (TEST_SESSIONS, D-028)
SYMBOLS = tuple(sys.argv[1:]) or UNIVERSE  # other symbols to check, as arguments
CHUNK = timedelta(days=7)  # one request per week: pages stay few


def fetch_news(client: NewsClient, start: datetime, end: datetime) -> pd.DataFrame:
    """One row per (article, universe symbol it is tagged with)."""
    rows = []
    chunk_start = start
    while chunk_start < end:
        chunk_end = min(chunk_start + CHUNK, end)
        news = client.get_news(
            NewsRequest(symbols=",".join(SYMBOLS), start=chunk_start, end=chunk_end)
        )
        assert isinstance(news, NewsSet)
        for article in news.data.get("news", []):
            text = len(article.headline) + len(article.summary)
            for symbol in set(article.symbols) & set(SYMBOLS):
                rows.append(
                    {
                        "id": article.id,
                        "symbol": symbol,
                        "time": pd.Timestamp(article.created_at).tz_convert("UTC"),
                        "source": article.source,
                        "tags": len(article.symbols),
                        "chars": text,
                        "has_summary": bool(article.summary.strip()),
                    }
                )
        chunk_start = chunk_end
    return pd.DataFrame(rows)


def coverage(news: pd.DataFrame, origins: pd.DatetimeIndex) -> pd.DataFrame:
    """Per symbol: articles, sessions with news, origins with news in the past 24 hours."""
    sessions = sorted(set(origins.tz_convert(NEW_YORK).date))
    rows = []
    for symbol in SYMBOLS:
        own = news[news.symbol == symbol]
        days = set(own.time.dt.tz_convert(NEW_YORK).dt.date)
        recent = [
            ((own.time < o) & (own.time >= o - pd.Timedelta(hours=24))).any()
            for o in origins
        ]
        rows.append(
            {
                "symbol": symbol,
                "articles": len(own),
                "per_session": round(len(own) / len(sessions), 1),
                "sessions_with_news": round(np.mean([d in days for d in sessions]), 2),
                "origins_with_24h_news": round(float(np.mean(recent)), 2),
            }
        )
    return pd.DataFrame(rows).set_index("symbol")


def main() -> None:
    settings = get_settings()
    trading = make_client(settings)
    client = NewsClient(
        api_key=settings.alpaca_api_key.get_secret_value(),
        secret_key=settings.alpaca_secret_key.get_secret_value(),
    )
    today = datetime.now(NEW_YORK).date()
    bar_starts = session_bar_starts(
        trading, today - timedelta(days=2 * SESSIONS), today
    )
    local = bar_starts.tz_convert(NEW_YORK)
    sessions = sorted(set(local.date))[-SESSIONS:]
    origins = bar_starts[np.isin(local.date, sessions) & local.hour.isin(ORIGIN_HOURS)]
    start = origins[0].to_pydatetime() - timedelta(days=1)
    end = origins[-1].to_pydatetime()

    news = fetch_news(client, start, end)
    articles = news.drop_duplicates("id")
    print(
        f"{sessions[0]} to {sessions[-1]}: {len(sessions)} sessions, {len(origins)} origins"
    )
    print(f"{len(articles)} articles, {len(news)} (article, symbol) pairs\n")
    print(coverage(news, origins).to_string(), "\n")
    print("Sources:", articles.source.value_counts().head(5).to_dict())
    print(f"Tagged with more than 5 symbols: {np.mean(articles.tags > 5):.0%}")
    print(f"With a summary: {articles.has_summary.mean():.0%}")
    hours = articles.time.dt.tz_convert(NEW_YORK)
    in_session = (
        (hours.dt.hour >= 9) & (hours.dt.hour < 16) & (hours.dt.day_of_week < 5)
    )
    print(f"Published during market hours: {in_session.mean():.0%}")
    # About 4 characters a token; the prompt around each article is not counted.
    tokens = articles.chars.sum() / 4
    print(
        f"Headline + summary: {articles.chars.mean():.0f} chars on average, "
        f"about {tokens / 1e6:.2f}M input tokens for all"
    )


if __name__ == "__main__":
    main()

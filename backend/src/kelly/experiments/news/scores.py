"""Each news article scored for its stock by Mistral Small 4, kept in its own table (D-062).

One call per article and symbol, only for those not scored yet with this prompt version:
an article is paid for once, then read by the ablation.

Run from `backend/` to score the articles of the last days, into the database at
`DATABASE_URL` (the local one): `uv run python -m kelly.experiments.news.scores [days]`
(default 120, which covers the backtest's 60 sessions).
"""

import sys
from datetime import UTC, datetime, timedelta

from mistralai.client import Mistral
from mistralai.client.models import SystemMessage, UserMessage
from mistralai.extra import response_format_from_pydantic_model
from pydantic import BaseModel, Field
from sqlalchemy import Engine

from kelly.agent.llm import make_mistral
from kelly.experiments.news.fetch import Article, get_news, make_news_client
from kelly.experiments.news.store import (
    NewsScore,
    make_store,
    save_scores,
    scored_articles,
)
from kelly.settings import UNIVERSE, get_settings

# The dated id, not "mistral-small-latest": a kept score must keep meaning the same model.
MODEL = "mistral-small-2603"  # Mistral Small 4
# Change it with the prompt: the articles are then scored again, next to the old scores.
PROMPT_VERSION = "v1"

# No date in the prompt: the model is not reminded when the article came out, so what it
# may know of the days after weighs less (the backtest's window may be in its training).
SYSTEM_PROMPT = """\
You read one financial news article about a listed company, given by its ticker, and
score it for that company's stock. Answer with two numbers:
- sentiment: the article's likely effect on the stock price, from -1 (clearly bad) to 1
  (clearly good); 0 when neutral or unclear.
- relevance: how much the article is about this company, from 0 (only mentions it) to 1
  (entirely about it).
Judge the article alone, from its headline and summary."""


class Score(BaseModel):
    sentiment: float = Field(ge=-1, le=1)
    relevance: float = Field(ge=0, le=1)


def score_article(client: Mistral, article: Article) -> NewsScore:
    messages: list[SystemMessage | UserMessage] = [
        SystemMessage(content=SYSTEM_PROMPT),
        UserMessage(
            content=f"Ticker: {article.symbol}\nHeadline: {article.headline}\n"
            f"Summary: {article.summary}"
        ),
    ]
    response = client.chat.complete(
        model=MODEL,
        messages=messages,
        response_format=response_format_from_pydantic_model(Score),
        temperature=0,
    )
    message = response.choices[0].message if response.choices else None
    content = message.content if message else None
    if not isinstance(content, str):
        raise TypeError(f"Mistral returned no score for article {article.id}")
    score = Score.model_validate_json(content)  # out of range: an error, not clipped
    return NewsScore(
        article_id=article.id,
        symbol=article.symbol,
        prompt_version=PROMPT_VERSION,
        published=article.published,
        headline=article.headline,
        sentiment=score.sentiment,
        relevance=score.relevance,
        model=MODEL,
    )


def score_new_articles(
    client: Mistral, engine: Engine, articles: list[Article]
) -> list[NewsScore]:
    """Score and save the articles not scored yet. Each score is saved as it comes: a
    failure halfway keeps what was paid for."""
    done = scored_articles(engine, PROMPT_VERSION)
    scores = []
    for article in articles:
        if (article.id, article.symbol) in done:
            continue
        score = score_article(client, article)
        save_scores(engine, [score])
        scores.append(score)
    return scores


def main() -> None:
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 120
    settings = get_settings()
    end = datetime.now(UTC)
    articles = get_news(
        make_news_client(settings), UNIVERSE, end - timedelta(days=days), end
    )
    engine = make_store(settings.database_url)
    scores = score_new_articles(make_mistral(settings), engine, articles)
    print(f"{len(articles)} articles, {len(scores)} scored now")


if __name__ == "__main__":
    main()

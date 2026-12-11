"""The news scores' table and its queries, apart from the journal (D-062).

The table has its own metadata: `make_engine` never creates it, so the production
database does not get it. Only `make_store` does, in the database an experiment runs on.
"""

from datetime import datetime

from sqlalchemy import Engine, MetaData
from sqlmodel import Field, Session, SQLModel, col, select

from kelly.journal.models import UTCDateTime
from kelly.journal.queries import make_engine


class ExperimentTable(SQLModel):
    """Base of the experiments' tables: not in SQLModel.metadata, which make_engine
    creates."""

    metadata = MetaData()


class NewsScore(ExperimentTable, table=True):
    """An article's score for one symbol, by Mistral Small 4. Scored once, read by the
    ablation; a new prompt version scores the articles again, next to the old scores."""

    __tablename__ = "news_score"

    article_id: int = Field(primary_key=True)  # Alpaca's article id
    symbol: str = Field(primary_key=True)
    prompt_version: str = Field(primary_key=True)
    published: datetime = Field(sa_type=UTCDateTime, index=True)
    headline: str
    sentiment: float  # from -1 (bad for the stock) to 1 (good)
    relevance: float  # from 0 (only mentions it) to 1 (about it)
    model: str


def make_store(database_url: str) -> Engine:
    """The journal's engine, with the news scores' table created too."""
    engine = make_engine(database_url)
    ExperimentTable.metadata.create_all(engine)
    return engine


def scored_articles(engine: Engine, prompt_version: str) -> set[tuple[int, str]]:
    """The (article, symbol) pairs already scored with this prompt version: not paid
    for twice."""
    with Session(engine) as session:
        pairs = session.exec(
            select(NewsScore.article_id, NewsScore.symbol).where(
                NewsScore.prompt_version == prompt_version
            )
        ).all()
    return set(pairs)


def save_scores(engine: Engine, scores: list[NewsScore]) -> None:
    """Not expired at commit, like a cycle: the scores stay readable afterwards."""
    with Session(engine, expire_on_commit=False) as session:
        session.add_all(scores)
        session.commit()


def news_scores(
    engine: Engine, prompt_version: str, start: datetime, end: datetime
) -> list[NewsScore]:
    """The scores of the articles published in [start, end), oldest first."""
    with Session(engine) as session:
        scores = session.exec(
            select(NewsScore)
            .where(
                NewsScore.prompt_version == prompt_version,
                col(NewsScore.published) >= start,
                col(NewsScore.published) < end,
            )
            .order_by(col(NewsScore.published), col(NewsScore.symbol))
        ).all()
    return list(scores)

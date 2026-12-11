"""News as past covariates for Timestral: two numbers per symbol and hourly bar (step 13).

- `news_sentiment`: what the recent news said, against the stock's usual tone. Each
  article counts as its relevance × (its sentiment − the mean sentiment of the symbol's
  earlier articles): Mistral's scores lean positive, and more for some stocks (NVDA about
  +0.5, JPM +0.15), so a raw mean would mostly say how often a stock is in the news.
- `news_attention`: how much news there was, log(1 + articles).

Both fade by half every session (7 bars): a news counts most in the hours after it. An
article belongs to the first bar that closes after it was published: news of the night
lands on the next session's first bar, and none is seen before it came out.
"""

import numpy as np
import pandas as pd

from kelly.experiments.news.store import NewsScore

HALF_LIFE_BARS = 7  # one session
DECAY = 0.5 ** (1 / HALF_LIFE_BARS)


def news_covariates(
    scores: list[NewsScore], bar_starts: pd.DatetimeIndex
) -> pd.DataFrame:
    """One symbol's covariates at `bar_starts` (UTC). `scores` are that symbol's, from
    as early as available: the earlier ones set the usual tone, only those published
    from the first bar on are counted."""
    published = pd.DatetimeIndex([s.published for s in scores], tz="UTC")
    order = np.argsort(published, kind="stable")
    published = published[order]
    sentiment = np.array([scores[i].sentiment for i in order])
    relevance = np.array([scores[i].relevance for i in order])

    # The mean of the earlier articles only; the first article has none to compare with.
    earlier_mean = np.zeros(len(sentiment))
    earlier_mean[1:] = np.cumsum(sentiment)[:-1] / np.arange(1, len(sentiment))
    value = relevance * (sentiment - earlier_mean)

    # The first bar closing strictly after publication: an article at 15:00 sharp missed
    # the bar that closed then.
    bar_ends = bar_starts + pd.Timedelta(hours=1)
    bar = bar_ends.searchsorted(published, side="right")
    counted = (published >= bar_starts[0]) & (bar < len(bar_starts))
    new_value = np.bincount(bar[counted], value[counted], minlength=len(bar_starts))
    new_count = np.bincount(bar[counted], minlength=len(bar_starts))

    sentiment_now, count_now = 0.0, 0.0
    rows = []
    for v, n in zip(new_value, new_count, strict=True):
        sentiment_now = sentiment_now * DECAY + v
        count_now = count_now * DECAY + n
        rows.append((sentiment_now, np.log1p(count_now)))
    return pd.DataFrame(
        rows, index=bar_starts, columns=["news_sentiment", "news_attention"]
    )

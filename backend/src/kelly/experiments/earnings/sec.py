"""Earnings release dates of Kelly's stocks, from their 8-K filings at the SEC.

A company files an 8-K with item 2.02 ("Results of Operations and Financial Condition")
when it publishes its quarterly results, usually minutes after the press release. The
SEC's time of acceptance says whether the results came before the open or after the
close, so which session the price reacts in: the same day, or the next one.

Prints the dates as Python lines, to copy into the hand-kept list in `dates.py` (like
the FOMC dates, D-018): nothing calls the SEC but this script.

The SEC asks every automated client to name itself with a contact address
(https://www.sec.gov/os/accessing-edgar-data). Set it yourself before running, then run
from `backend/`:

    export SEC_USER_AGENT="Your Name your.address@example.com"
    uv run python -m kelly.experiments.earnings.sec [since, default 2025-01-01]
"""

import json
import os
import sys
import urllib.request
from datetime import date, datetime, time
from time import sleep
from typing import Any

from kelly.data.calendar import next_weekday
from kelly.settings import NEW_YORK

STOCKS = ("AAPL", "MSFT", "NVDA", "JPM", "LLY", "WMT")  # the ETFs report no earnings
OPEN, CLOSE = time(9, 30), time(16)  # New York


def get_json(url: str, user_agent: str) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": user_agent})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = response.read()
    sleep(0.2)  # the SEC allows 10 requests a second
    return json.loads(data)


def ciks(user_agent: str) -> dict[str, int]:
    """The SEC's company number for each stock."""
    companies = get_json("https://www.sec.gov/files/company_tickers.json", user_agent)
    return {
        c["ticker"]: c["cik_str"] for c in companies.values() if c["ticker"] in STOCKS
    }


def earnings_filings(cik: int, since: date, user_agent: str) -> list[datetime]:
    """When each 8-K with item 2.02 was accepted, in New York time, from `since` on.
    The SEC gives the time in UTC: Apple's results, out at 16:30 New York, read 21:30
    in winter and 20:30 in summer. A company that files a lot (JPM's prospectuses) has
    only its last year in the main answer; the older filings are in archive files."""
    url = f"https://data.sec.gov/submissions/CIK{cik:010d}.json"
    filings = get_json(url, user_agent)["filings"]
    tables = [filings["recent"]] + [
        get_json(f"https://data.sec.gov/submissions/{f['name']}", user_agent)
        for f in filings["files"]
        if date.fromisoformat(f["filingTo"]) >= since
    ]
    accepted = [
        datetime.fromisoformat(when).astimezone(NEW_YORK)
        for table in tables
        for form, items, when in zip(
            table["form"], table["items"], table["acceptanceDateTime"], strict=True
        )
        if form == "8-K" and "2.02" in items.split(",")
    ]
    return sorted(a for a in accepted if a.date() >= since)


def timing(accepted: datetime) -> str:
    if accepted.time() < OPEN:
        return "before the open"
    if accepted.time() >= CLOSE:
        return "after the close"
    return "during the session"


def reaction_day(accepted: datetime) -> date:
    """The session the price reacts in: the same day if the results came before the
    close, the next weekday if after (a market holiday then is not checked: rare)."""
    day = accepted.date()
    return next_weekday(day) if accepted.time() >= CLOSE else day


def main() -> None:
    user_agent = os.environ.get("SEC_USER_AGENT")
    if not user_agent:
        sys.exit("Set SEC_USER_AGENT to your name and contact address (see the top).")
    since = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else date(2025, 1, 1)
    for symbol, cik in sorted(ciks(user_agent).items()):
        print(f"# {symbol} (CIK {cik}): accepted at the SEC (New York), timing")
        for accepted in earnings_filings(cik, since, user_agent):
            day = reaction_day(accepted)
            print(f'    ("{symbol}", date({day.year}, {day.month}, {day.day})),'
                  f"  # {accepted:%Y-%m-%d %H:%M}, {timing(accepted)}")  # fmt: skip
    print(f"\nRead on {datetime.now():%Y-%m-%d %H:%M}.")


if __name__ == "__main__":
    main()

"""Kelly's decision: one structured call to Mistral Large 4, answered as `Targets`.

The prompt carries what Kelly needs every cycle (signals, positions, equity). The answer is
read straight into `Targets`, so a malformed or inconsistent book raises instead of being
traded (D-014). Step 6 replaces this final answer with the `submit_targets` tool (D-022).
"""

from datetime import datetime

import pandas as pd
from mistralai.client import Mistral

from kelly.broker import Position
from kelly.decision import Targets
from kelly.pipeline import HORIZON

# A dated version, not "mistral-large-latest": the model must not change under Kelly
# during the week, or cycles could not be compared or replayed.
MODEL = "mistral-large-4-0"
# Low but not zero: decisions stay steady, and step 12 can still sample several answers
# to measure how consistent they are.
TEMPERATURE = 0.3

SYSTEM_PROMPT = f"""\
You are Kelly, an autonomous trader running a long/short book on a paper account.

Each cycle you get, per symbol, signals from Timestral, a time-series forecasting model,
for the price {HORIZON} session hours ahead:
- median_return: median forecast price against the last close (0.004 = +0.4%).
- p_up: probability that the price ends above the last close.
- range_width: width of the 80% forecast range, relative to the last close. Wider means
  less certain.

Decide a target position for every symbol: long, short or flat, with a size as a fraction
of equity. Closing a position is a flat target.
- Go long or short only when the forecast gives an edge; otherwise stay flat. Size by
  conviction and by uncertainty: smaller when the range is wide.
- For each long or short, give a thesis, an invalidation level (the price that proves the
  thesis wrong; it becomes the stop), a target price and a horizon in session hours.
- In the rationale, cite the numbers you used, exactly as given.
- A risk engine enforces these limits after you: at most 0.15 per symbol, gross exposure
  (sum of sizes) at most 1.0, net exposure (longs minus shorts) between -0.5 and 0.5.
  Propose sizes you would accept as final, within these limits.
"""


def build_prompt(
    signals: pd.DataFrame, positions: list[Position], equity: float, now: datetime
) -> str:
    """The cycle's inputs as text: account, open positions, signals per symbol."""
    if positions:
        lines = [
            f"- {p.symbol}: {p.side} {p.qty:g} shares, {p.market_value / equity:+.4f}"
            " of equity"
            for p in positions
        ]
        book = "\n".join(lines)
    else:
        book = "none"
    table = signals.to_string(float_format="{:.4f}".format)
    return (
        f"Time: {now.isoformat(timespec='minutes')}\n"
        f"Equity: {equity:.2f}\n\n"
        f"Open positions:\n{book}\n\n"
        f"Signals ({HORIZON} session hours ahead):\n{table}\n"
    )


def decide(client: Mistral, prompt: str) -> Targets:
    """Ask Mistral Large 4 for the book. Raises if the answer is missing or invalid."""
    response = client.chat.parse(
        Targets,
        model=MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        temperature=TEMPERATURE,
    )
    message = response.choices[0].message if response.choices else None
    if message is None or message.parsed is None:
        raise ValueError(f"Mistral returned no decision: {response}")
    return message.parsed


if __name__ == "__main__":
    from zoneinfo import ZoneInfo

    from kelly.broker import get_account, get_positions, make_client
    from kelly.forecast import load_forecaster
    from kelly.market_data import make_data_client
    from kelly.pipeline import forecast_universe
    from kelly.settings import Settings

    settings = Settings()
    trading = make_client(settings)
    now = datetime.now(ZoneInfo("America/New_York"))
    signals, _ = forecast_universe(
        trading, make_data_client(settings), load_forecaster(), now.date()
    )
    prompt = build_prompt(
        signals, get_positions(trading), get_account(trading).equity, now
    )
    print(prompt)
    targets = decide(
        Mistral(api_key=settings.mistral_api_key.get_secret_value()), prompt
    )
    print(targets.model_dump_json(indent=2))

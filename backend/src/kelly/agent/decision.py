"""What Kelly decides: one target position per symbol, with the thesis behind it (D-021).

This is the structured output asked from the LLM, and the base of the journal's
`Decision` table (D-020: one model for both). It only checks that an answer is well formed
and consistent; the limits (15% per symbol, gross and net exposure) belong to the risk
engine (D-005).
"""

from decimal import Decimal, InvalidOperation
from typing import Any, Literal, Self

from pydantic import BaseModel, ValidationInfo, field_validator, model_validator
from sqlalchemy import String
from sqlmodel import Field, SQLModel

from kelly.data.market_data import UNIVERSE

# What Mistral writes for "nothing" in an optional field (D-048).
EMPTY = ("", "null", "none")


class TargetPosition(SQLModel):
    """The position Kelly wants on one symbol. Closing a position is a flat target.

    Validated when the LLM's answer is read. The journal's table does not validate again,
    so a saved row still loads if a rule here gets stricter later.
    """

    symbol: str
    # SQLModel cannot map a Literal to a column by itself: stored as plain text.
    direction: Literal["long", "short", "flat"] = Field(sa_type=String)
    size: float = Field(ge=0, le=1, description="Fraction of equity: 0.08 = 8%.")
    confidence: float = Field(ge=0, le=1)
    rationale: str = Field(min_length=1, description="Cites the input numbers used.")
    thesis: str | None = Field(default=None, description="Why hold it; null if flat.")
    # Exact decimals like every price in the journal (D-020). The LLM may write a number or
    # a string: both give the same Decimal.
    invalidation: Decimal | None = Field(
        default=None,
        gt=0,
        max_digits=12,
        decimal_places=4,
        description="Price that proves the thesis wrong: the stop.",
    )
    target: Decimal | None = Field(
        default=None,
        gt=0,
        max_digits=12,
        decimal_places=4,
        description="Price to take profit.",
    )
    horizon_hours: int | None = Field(
        default=None,
        ge=1,
        description="Session hours the thesis should take to play out.",
    )

    @model_validator(mode="before")
    @classmethod
    def drop_empty(cls, data: Any) -> Any:
        """Read what Mistral writes for "nothing" as nothing (D-048).

        In strict mode it fills every key, and often writes "null" as a string: on a flat
        target, which needs no thesis, levels or horizon, refusing that cost a resubmission
        most cycles. So a flat target's thesis, levels and horizon are dropped, whatever
        they say, and "null", "none" or "" in them means none on a long or short too.
        """
        if not isinstance(data, dict):
            return data
        flat = data.get("direction") == "flat"
        data = dict(data)
        for key in ("thesis", "invalidation", "target", "horizon_hours"):
            value = data.get(key)
            empty = isinstance(value, str) and value.strip().lower() in EMPTY
            if key in data and (flat or empty):
                data[key] = None
        return data

    @field_validator("invalidation", "target", mode="before")
    @classmethod
    def round_price(cls, value: Any) -> Any:
        """Round a price to the 4 decimals the journal keeps (D-020), instead of refusing it.

        The schema sent to Mistral cannot say "at most 4 decimals", and a computed stop
        (close x 0.985) easily has more: refusing it would fail the whole cycle.
        """
        if isinstance(value, Decimal | float | int | str):
            try:
                return Decimal(str(value)).quantize(Decimal("0.0001"))
            except InvalidOperation:
                return value  # not a number, like "672.10 USD": pydantic refuses it
        return value

    @model_validator(mode="after")
    def check_consistent(self) -> Self:
        if self.symbol not in UNIVERSE:
            raise ValueError(f"{self.symbol} is not in the universe {UNIVERSE}")
        levels = (self.thesis, self.invalidation, self.target, self.horizon_hours)
        if self.direction == "flat":
            if self.size != 0 or any(level is not None for level in levels):
                raise ValueError(
                    "a flat target has size 0 and no thesis, levels or horizon"
                )
            return self
        stop, goal = self.invalidation, self.target
        if (
            self.size == 0
            or self.thesis is None
            or stop is None
            or goal is None
            or self.horizon_hours is None
        ):
            raise ValueError(
                "a long or short target needs a size above 0, a thesis, an invalidation"
                " level, a target and a horizon"
            )
        # Which side of the current price each level is on is checked by the risk engine,
        # with the live price (step 6). Here only their order: stop and target on each side.
        if self.direction == "long" and not stop < goal:
            raise ValueError("a long needs its invalidation level below its target")
        if self.direction == "short" and not stop > goal:
            raise ValueError("a short needs its invalidation level above its target")
        return self


class Targets(BaseModel):
    """Kelly's whole book for one cycle: exactly one target per symbol of the universe.

    Reading the LLM's answer, the expected symbols can be narrowed to those it was shown,
    with `context={"symbols": [...]}` (the code decides the others).
    """

    targets: list[TargetPosition]

    @model_validator(mode="after")
    def check_one_per_symbol(self, info: ValidationInfo) -> Self:
        expected = (info.context or {}).get("symbols", UNIVERSE)
        symbols = [target.symbol for target in self.targets]
        if sorted(symbols) != sorted(expected):
            raise ValueError(
                f"expected one target for each of {expected}, got {symbols}"
            )
        return self

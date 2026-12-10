"""One target position per symbol, with its thesis (D-021): the LLM's structured output
and the journal's `Decision` (D-020). Well-formedness only; limits are the risk engine's
(D-005)."""

from decimal import Decimal, InvalidOperation
from typing import Any, Literal, Self

from pydantic import BaseModel, ValidationInfo, field_validator, model_validator
from sqlalchemy import String
from sqlmodel import Field, SQLModel

from kelly.settings import UNIVERSE

# What Mistral writes for "nothing" in an optional field (D-048).
EMPTY = ("", "null", "none")


class TargetPosition(SQLModel):
    """The position wanted on one symbol. A flat target closes it."""

    # The docstring above is the schema's description: the LLM reads it. The journal's
    # table does not validate again, so old rows load if a rule gets stricter.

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
        """Read Mistral's "null" strings as nothing (D-048): strict mode fills every key,
        and refusing them cost a resubmission most cycles."""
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
        """Round to the journal's 4 decimals (D-020): the schema cannot ask for that."""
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
        # Only the levels' order here; the risk engine checks them against the live price.
        if self.direction == "long" and not stop < goal:
            raise ValueError("a long needs its invalidation level below its target")
        if self.direction == "short" and not stop > goal:
            raise ValueError("a short needs its invalidation level above its target")
        return self


class Targets(BaseModel):
    """One target for each symbol shown in the prompt."""

    # The docstring above is the schema's description: the LLM reads it. The symbols are
    # the universe's, or those of `context={"symbols": [...]}`.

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

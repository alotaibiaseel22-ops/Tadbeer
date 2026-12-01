"""Field types shared by the LLM output schemas."""

from __future__ import annotations

from pydantic import BeforeValidator


def clamped(low: int, high: int) -> BeforeValidator:
    """Pull an out-of-range number into [low, high] instead of rejecting it.

    Strict structured output cannot express numeric ranges, so the model can
    return, say, a 0-day milestone. Failing a whole stage over that would be
    out of proportion: the nearest valid value is what anyone would pick.
    """

    def clamp(value):
        if isinstance(value, bool) or not isinstance(value, int | float):
            return value
        return min(high, max(low, round(value)))

    return BeforeValidator(clamp)

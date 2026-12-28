"""What an application's tokens cost, roughly, from Claude's published list prices.

An estimate only. It leaves out two things the token counts cannot show: tokens written
to the prompt cache cost a quarter more than plain input (they are counted as input here),
and claude-haiku-5-5 has a higher rate for requests over 100,000 tokens.
"""

from __future__ import annotations

from typing import NamedTuple, Optional


class Price(NamedTuple):
    """USD per million tokens."""

    input: float
    cache_read: float
    output: float


# Cache reads have their own published price; it is not the same share of input everywhere.
PRICES: dict[str, Price] = {
    "claude-opus-5-6": Price(4.00, 0.20, 20.00),
    "claude-fable-5-2": Price(8.00, 0.20, 40.00),
    "claude-sonnet-5-6": Price(2.00, 0.10, 10.00),
    "claude-haiku-5-5": Price(0.10, 0.01, 0.50),
}


def estimate(model: str, input_tokens: int, cache_read_tokens: int, output_tokens: int) -> Optional[float]:
    """USD, or None for a model without a known price. `input_tokens` leaves out cache reads."""
    price = PRICES.get(model)
    if price is None:
        return None
    total = input_tokens * price.input + cache_read_tokens * price.cache_read + output_tokens * price.output
    return total / 1_000_000

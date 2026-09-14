from __future__ import annotations

from funding_arb.venues.base import FundingQuote
from funding_arb.venues.variational import FALLBACK_SPREAD_BPS

# Fallback taker fees as fractions of notional, used only when the venue does not
# publish a live fee on the quote. Lighter's zero is its documented standard-account
# rate; its live figure now arrives on FundingQuote.taker_fee and takes precedence.
TAKER_FEE: dict[str, float] = {
    "hyperliquid": 0.00045,
    "lighter": 0.0,
    "risex": 0.00030,
}


def leg_cost(q: FundingQuote) -> float:
    """Cost of crossing on one venue, one side, as a fraction of notional."""
    if q.venue == "variational":
        # base_spread_bps is the full bid/ask width (corroborated by quotes.base).
        # Crossing once costs half the width relative to midpoint. This excludes
        # hedging costs and size impact; it is only an indicative base cost.
        bps = q.quoted_spread_bps if q.quoted_spread_bps is not None else FALLBACK_SPREAD_BPS
        return bps / 2e4
    if q.taker_fee is not None:
        return q.taker_fee  # what the venue charges right now beats our constant
    return TAKER_FEE[q.venue]  # unknown venue raises rather than reading as free


def round_trip_cost(a: FundingQuote, b: FundingQuote) -> float:
    """Both legs, entry and exit."""
    return (leg_cost(a) + leg_cost(b)) * 2

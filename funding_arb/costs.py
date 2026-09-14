from __future__ import annotations

from funding_arb.venues.base import FundingQuote
from funding_arb.venues.variational import FALLBACK_SPREAD_BPS

# Taker fees as decimals. Lighter's zero is confirmed from its own API.
TAKER_FEE: dict[str, float] = {
    "hyperliquid": 0.00045,
    "lighter": 0.0,
    "risex": 0.00030,
}


def leg_cost(q: FundingQuote) -> float:
    """Cost of crossing on one venue, one side, as a fraction of notional."""
    if q.venue == "variational":
        # No explicit fee — the cost is the quoted spread.
        bps = q.quoted_spread_bps if q.quoted_spread_bps is not None else FALLBACK_SPREAD_BPS
        return bps / 1e4
    return TAKER_FEE[q.venue]  # unknown venue raises rather than reading as free


def round_trip_cost(a: FundingQuote, b: FundingQuote) -> float:
    """Both legs, entry and exit."""
    return (leg_cost(a) + leg_cost(b)) * 2

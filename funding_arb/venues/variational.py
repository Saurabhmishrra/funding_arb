from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

from funding_arb.normalize import canon_symbol, classify_from_name
from funding_arb.venues.base import FundingQuote, clean_bid_ask, http_json

URL = "https://omni-client-api.prod.ap-northeast-1.variational.io/metadata/stats"

# base_spread_bps is absent on some listings (6 of 553 on the committed fixture, all
# of them synthetic RWA swaps). Falling back to zero would present a real cost as
# free, so the fallback is deliberately pessimistic — it has to sit at the wrong end
# of the distribution, not the middle, or it understates cost and thereby inflates
# net_apr and shortens breakeven_days on exactly the rows we cannot measure.
#
# Measured over the 547 listings that do quote a spread: median 14.39 bps, p10 6.32,
# p90 27.40 (27.53 by nearest rank), p95 32.36, max 110.52. The previous 5.0 was
# optimistic, not conservative: 95.6% of real listings were wider than it. 28.0 sits
# at or above both p90 estimates, so ~10% of listings remain wider.
FALLBACK_SPREAD_BPS = 28.0

# A quote older than this is not tradeable; its bid/ask is dropped.
QUOTE_MAX_AGE_S = 300


def _quote_epoch(s: str | None) -> float | None:
    """Parse e.g. 2026-09-13T21:21:30.696284526Z as a UTC epoch; None if unparseable."""
    if not s:
        return None
    try:
        s = s.rstrip("Z")
        head, _, frac = s.partition(".")
        s = f"{head}.{frac[:6]}" if frac else head
        return datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp()
    except (ValueError, AttributeError):
        return None


class VariationalAdapter:
    name = "variational"

    def fetch(self) -> list[FundingQuote]:
        return self.parse(http_json(URL), now=time.time())

    def parse(self, raw: Any, now: float) -> list[FundingQuote]:
        out: list[FundingQuote] = []
        for listing in raw.get("listings", []):
            base, mult = canon_symbol(listing["ticker"])
            mark = float(listing["mark_price"])
            oi_raw = listing.get("open_interest") or {}
            long_oi = float(oi_raw.get("long_open_interest") or 0.0)
            short_oi = float(oi_raw.get("short_open_interest") or 0.0)
            spread = listing.get("base_spread_bps")
            quotes = listing.get("quotes") or {}
            size_1k = quotes.get("size_1k") or {}
            quoted_at = _quote_epoch(quotes.get("updated_at"))
            if quoted_at is None or now - quoted_at > QUOTE_MAX_AGE_S:
                bid, ask = None, None
            else:
                bid, ask = clean_bid_ask(size_1k.get("bid"), size_1k.get("ask"))
            out.append(
                FundingQuote(
                    venue=self.name,
                    base=base,
                    venue_symbol=listing["ticker"],
                    multiplier=mult,
                    asset_class=classify_from_name(base, listing.get("name")),
                    # ALREADY ANNUALIZED. funding_interval_s is informational only.
                    apr=float(listing["funding_rate"]),
                    native_rate=float(listing["funding_rate"]),
                    native_interval_s=int(listing.get("funding_interval_s") or 28800),
                    mark_price=mark,
                    # Already USDC, not token quantities. The platform total is
                    # twice the sum of these taker sides (OLP is counterparty).
                    # Use one-sided economic OI, comparable to order-book venues.
                    open_interest_usd=long_oi + short_oi,
                    next_funding_time_ms=None,
                    quoted_spread_bps=(float(spread) if spread is not None
                                       else FALLBACK_SPREAD_BPS),
                    fetched_at=now,
                    rate_basis_s=365 * 86400,
                    bid=bid,
                    ask=ask,
                )
            )
        return out

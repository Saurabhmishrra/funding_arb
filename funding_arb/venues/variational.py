from __future__ import annotations

import time
from typing import Any

from funding_arb.normalize import canon_symbol, classify_from_name
from funding_arb.venues.base import FundingQuote, http_json

URL = "https://omni-client-api.prod.ap-northeast-1.variational.io/metadata/stats"

# base_spread_bps is absent on some listings. Falling back to zero would present a
# real cost as free, so the fallback is deliberately pessimistic.
FALLBACK_SPREAD_BPS = 5.0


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
                    open_interest_usd=(long_oi + short_oi) / 2 * mark,
                    next_funding_time_ms=None,
                    quoted_spread_bps=(float(spread) if spread is not None
                                       else FALLBACK_SPREAD_BPS),
                    fetched_at=now,
                )
            )
        return out

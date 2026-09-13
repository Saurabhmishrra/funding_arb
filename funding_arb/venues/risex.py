from __future__ import annotations

import time
from typing import Any

from funding_arb.normalize import canon_symbol
from funding_arb.venues.base import FundingQuote, http_json

URL = "https://api.rise.trade/v1/markets"
HOURLY_TO_APR = 24 * 365   # 8760
EIGHT_HOUR_TO_APR = 3 * 365  # 1095


class RisexAdapter:
    name = "risex"

    def fetch(self) -> list[FundingQuote]:
        return self.parse(http_json(URL), now=time.time())

    def selfcheck_ratio(self, market: dict) -> float:
        """APR from the hourly field over APR from the 8h field. Should be 1.0."""
        hourly = float(market["current_funding_rate"]) * HOURLY_TO_APR
        eight = float(market["funding_rate_8h"]) * EIGHT_HOUR_TO_APR
        if eight == 0:
            return 1.0 if hourly == 0 else float("inf")
        return hourly / eight

    def parse(self, raw: Any, now: float) -> list[FundingQuote]:
        out: list[FundingQuote] = []
        for m in raw["data"]["markets"]:
            if not m.get("active"):
                continue
            base, mult = canon_symbol(m["display_name"])
            mark = float(m["mark_price"])
            nft = m.get("next_funding_time")
            out.append(
                FundingQuote(
                    venue=self.name,
                    base=base,
                    venue_symbol=m["display_name"],
                    multiplier=mult,
                    asset_class="unknown",
                    apr=float(m["current_funding_rate"]) * HOURLY_TO_APR,
                    native_rate=float(m["current_funding_rate"]),
                    native_interval_s=int(int(m.get("funding_interval") or 3600000000000) // 1_000_000_000),
                    mark_price=mark,
                    open_interest_usd=float(m.get("open_interest") or 0.0) * mark,
                    next_funding_time_ms=(int(nft) // 1_000_000) if nft else None,
                    quoted_spread_bps=None,
                    fetched_at=now,
                )
            )
        return out

from __future__ import annotations

import sys
import time
from typing import Any

from funding_arb.normalize import canon_symbol
from funding_arb.venues.base import FundingQuote, http_json

URL = "https://api.rise.trade/v1/markets"
HOURLY_TO_APR = 24 * 365   # 8760
EIGHT_HOUR_TO_APR = 3 * 365  # 1095

# RISEx declares what each market is; that beats anything we could infer from the
# ticker. Observed values on the live payload: crypto, commodity, stocks, index_etf,
# plus "" on a deprecated listing. Anything unrecognised maps to "unknown" so a new
# category RISEx invents is excluded by the default gates rather than assumed crypto.
# RISEx publishes the same funding rate twice, hourly and 8-hourly, so each market
# validates our unit constant for free. Every active market on both the committed
# fixture and the live payload agrees to within 1e-10, because the 8h field is
# computed as exactly 8x the hourly one — so a real divergence means the API
# changed meaning under us, not that the market is noisy.
SELFCHECK_TOL = 1e-6

CATEGORY_CLASS = {
    "crypto": "crypto",
    "commodity": "rwa",
    "stocks": "rwa",
    "index_etf": "rwa",
}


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

    def _selfcheck_ok(self, market: dict) -> bool:
        """Does this market's hourly rate still agree with its 8h rate?

        Divergence is handled by SKIPPING the row rather than raising, and the
        choice is deliberate. The check is per market, so a divergence only
        impeaches that market's APR; sinking the whole venue over one bad listing
        would make the scanner brittle for no safety gain. A silently wrong APR is
        worse than a missing row — you cannot lose money on a row that isn't there.
        If RISEx changes its API globally then every market diverges, every row is
        skipped, and RISEx simply stops contributing, which is loud rather than
        wrong. Every skip is named on stderr so it can never be silent.
        """
        try:
            ratio = self.selfcheck_ratio(market)
        except (KeyError, TypeError, ValueError) as exc:
            print(f"warning: risex {market.get('display_name')!r} cannot be "
                  f"self-checked ({exc}); row skipped", file=sys.stderr)
            return False
        if abs(ratio - 1.0) <= SELFCHECK_TOL:
            return True
        print(f"warning: risex {market.get('display_name')!r} self-check ratio "
              f"{ratio:.6g} != 1.0 — hourly and 8h funding fields disagree, so the "
              f"APR cannot be validated; row skipped", file=sys.stderr)
        return False

    def parse(self, raw: Any, now: float) -> list[FundingQuote]:
        out: list[FundingQuote] = []
        for m in raw["data"]["markets"]:
            if not m.get("active"):
                continue
            if not self._selfcheck_ok(m):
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
                    asset_class=CATEGORY_CLASS.get(m.get("category") or "", "unknown"),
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

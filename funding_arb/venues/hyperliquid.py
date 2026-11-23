from __future__ import annotations

import time
from typing import Any

from funding_arb.normalize import canon_symbol
from funding_arb.venues.base import FundingQuote, clean_bid_ask, http_json

URL = "https://api.hyperliquid.xyz/info"
HOURLY_TO_APR = 24 * 365  # 8760


class HyperliquidAdapter:
    name = "hyperliquid"

    def fetch(self) -> list[FundingQuote]:
        raw = http_json(URL, payload={"type": "metaAndAssetCtxs"})
        return self.parse(raw, now=time.time())

    def parse(self, raw: Any, now: float) -> list[FundingQuote]:
        universe, ctxs = raw[0]["universe"], raw[1]
        if len(universe) != len(ctxs):
            raise ValueError("Hyperliquid metadata/context length mismatch")
        out: list[FundingQuote] = []
        for asset, ctx in zip(universe, ctxs):
            if asset.get("isDelisted"):
                continue
            base, mult = canon_symbol(asset["name"])
            mark = float(ctx["markPx"])
            impact = ctx.get("impactPxs")
            bid, ask = (clean_bid_ask(impact[0], impact[1])
                        if isinstance(impact, list) and len(impact) == 2 else (None, None))
            out.append(
                FundingQuote(
                    venue=self.name,
                    base=base,
                    venue_symbol=asset["name"],
                    multiplier=mult,
                    asset_class="unknown",
                    apr=float(ctx["funding"]) * HOURLY_TO_APR,
                    native_rate=float(ctx["funding"]),
                    native_interval_s=3600,
                    mark_price=mark,
                    open_interest_usd=float(ctx["openInterest"]) * mark,
                    next_funding_time_ms=None,
                    quoted_spread_bps=None,
                    fetched_at=now,
                    rate_basis_s=3600,
                    bid=bid,
                    ask=ask,
                )
            )
        return out

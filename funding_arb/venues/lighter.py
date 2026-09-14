from __future__ import annotations

import time
from collections import defaultdict
from typing import Any

from funding_arb.normalize import canon_symbol
from funding_arb.venues.base import FundingQuote, http_json

FUNDING_URL = "https://mainnet.zklighter.elliot.ai/api/v1/funding-rates"
BOOKS_URL = "https://mainnet.zklighter.elliot.ai/api/v1/orderBookDetails"
EIGHT_HOUR_TO_APR = 3 * 365  # 1095


class LighterAdapter:
    name = "lighter"

    def fetch(self) -> list[FundingQuote]:
        funding = http_json(FUNDING_URL)
        books = http_json(BOOKS_URL)
        return self.parse(funding, books, now=time.time())

    def parse(self, funding_raw: Any, books_raw: Any, now: float) -> list[FundingQuote]:
        books = {b["symbol"]: b for b in books_raw.get("order_book_details", [])}
        out: list[FundingQuote] = []
        for row in funding_raw.get("funding_rates", []):
            if row.get("exchange") != "lighter":
                continue
            book = books.get(row["symbol"])
            if book is None:
                continue  # no mark price means no usable notional
            base, mult = canon_symbol(row["symbol"])
            mark = float(book.get("mark_price") or 0.0)
            oi = float(book.get("open_interest") or 0.0) * mark
            out.append(
                FundingQuote(
                    venue=self.name,
                    base=base,
                    venue_symbol=row["symbol"],
                    multiplier=mult,
                    asset_class="unknown",
                    apr=float(row["rate"]) * EIGHT_HOUR_TO_APR,
                    native_rate=float(row["rate"]),
                    native_interval_s=28800,
                    mark_price=mark,
                    open_interest_usd=oi,
                    next_funding_time_ms=None,
                    quoted_spread_bps=None,
                    fetched_at=now,
                )
            )
        return out

    def reference_rates(self, funding_raw: Any) -> dict[str, dict[str, float]]:
        """{exchange: {base: apr}} for every non-Lighter exchange in the payload.

        These are independent second opinions used by the calibration guard.
        """
        refs: dict[str, dict[str, float]] = defaultdict(dict)
        for row in funding_raw.get("funding_rates", []):
            ex = row.get("exchange")
            if ex == "lighter":
                continue
            base, _ = canon_symbol(row["symbol"])
            refs[ex][base] = float(row["rate"]) * EIGHT_HOUR_TO_APR
        return dict(refs)

    def fetch_references(self) -> dict[str, dict[str, float]]:
        return self.reference_rates(http_json(FUNDING_URL))

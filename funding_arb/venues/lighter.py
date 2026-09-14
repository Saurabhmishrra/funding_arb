from __future__ import annotations

import time
from collections import defaultdict
from typing import Any

from funding_arb.normalize import canon_symbol
from funding_arb.venues.base import FundingQuote, http_json

FUNDING_URL = "https://mainnet.zklighter.elliot.ai/api/v1/funding-rates"
BOOKS_URL = "https://mainnet.zklighter.elliot.ai/api/v1/orderBookDetails"
EIGHT_HOUR_TO_APR = 3 * 365  # 1095


def taker_fee_fraction(book: dict) -> float | None:
    """Lighter's live taker fee for one market as a fraction of notional.

    The API reports fees as PERCENTAGES, hence the /100: Lighter's published
    premium-tier taker fee of 0.0280% arrives as "0.0280". Corroborated inside the
    same payload — liquidation_fee "1.0000" is the standard 1% penalty rather than
    100% of notional, and base_interest_rate "0.0100" is the 0.01%/8h baseline.

    Every market currently quotes 0.0000 with fees enabled, so this returns 0.0
    today. It exists so that the day Lighter flips is_taker_fee_enabled or raises
    taker_fee, the cost model follows instead of quoting a silent zero leg.

    Returns None when the payload does not say, so the caller falls back to the
    TAKER_FEE constant rather than inventing a free trade.
    """
    enabled = book.get("is_taker_fee_enabled")
    if enabled is None:
        return None
    if not enabled:
        return 0.0  # the venue says this market is not charged a taker fee
    raw = book.get("taker_fee")
    if raw is None:
        return None
    try:
        return float(raw) / 100.0
    except (TypeError, ValueError):
        return None


class LighterAdapter:
    name = "lighter"

    def fetch(self) -> list[FundingQuote]:
        funding = http_json(FUNDING_URL)
        fetched_at = time.time()
        self._funding_raw = funding
        books = http_json(BOOKS_URL)
        return self.parse(funding, books, now=fetched_at)

    def parse(self, funding_raw: Any, books_raw: Any, now: float) -> list[FundingQuote]:
        books = {b["symbol"]: b for b in books_raw.get("order_book_details", [])}
        out: list[FundingQuote] = []
        for row in funding_raw.get("funding_rates", []):
            if row.get("exchange") != "lighter":
                continue
            book = books.get(row["symbol"])
            if book is None:
                continue  # no mark price means no usable notional
            if (book.get("status", "active") != "active"
                    or book.get("market_type", "perp") != "perp"
                    or book.get("market_config", {}).get("force_reduce_only")):
                continue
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
                    native_interval_s=3600,
                    mark_price=mark,
                    open_interest_usd=oi,
                    next_funding_time_ms=None,
                    quoted_spread_bps=None,
                    fetched_at=now,
                    taker_fee=taker_fee_fraction(book),
                    rate_basis_s=28800,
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
        raw = getattr(self, "_funding_raw", None)
        return self.reference_rates(raw if raw is not None else http_json(FUNDING_URL))

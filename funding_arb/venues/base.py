from __future__ import annotations

import json
import math
import time
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Protocol

UA = {"User-Agent": "funding-arb/1.0", "Content-Type": "application/json"}


@dataclass(frozen=True)
class FundingQuote:
    venue: str
    base: str
    venue_symbol: str
    multiplier: int
    asset_class: str
    apr: float
    native_rate: float
    native_interval_s: int
    mark_price: float
    open_interest_usd: float | None
    next_funding_time_ms: int | None
    quoted_spread_bps: float | None
    fetched_at: float
    # The venue's own taker fee for this market, as a fraction of notional, when it
    # publishes one. None means "not quoted" — costs.py then falls back to a constant.
    taker_fee: float | None = None
    # Rate quotation basis is separate from the cash-payment interval.
    # Variational quotes annualized; Lighter's comparison feed quotes per 8h.
    rate_basis_s: int | None = None
    # Executable bid/ask at small size (Hyperliquid impact prices, Variational's $1k quote),
    # not top-of-book; same per-contract units as mark_price. Both set or both None.
    bid: float | None = None
    ask: float | None = None

    def __post_init__(self):
        for name in ("apr", "native_rate", "mark_price", "fetched_at"):
            if not math.isfinite(getattr(self, name)):
                raise ValueError(f"{self.venue} {self.venue_symbol}: invalid {name}")
        if self.mark_price <= 0 or self.multiplier <= 0 or self.native_interval_s <= 0:
            raise ValueError(f"{self.venue} {self.venue_symbol}: nonpositive price/interval/multiplier")
        for name in ("open_interest_usd", "quoted_spread_bps", "taker_fee"):
            value = getattr(self, name)
            if value is not None and (not math.isfinite(value) or value < 0):
                raise ValueError(f"{self.venue} {self.venue_symbol}: invalid {name}")
        if self.rate_basis_s is not None and self.rate_basis_s <= 0:
            raise ValueError("rate_basis_s must be positive")
        if (self.bid is None) != (self.ask is None):
            raise ValueError(f"{self.venue} {self.venue_symbol}: bid and ask must both be set or both None")
        if self.bid is not None and not (
            math.isfinite(self.bid) and math.isfinite(self.ask) and 0 < self.bid <= self.ask
        ):
            raise ValueError(f"{self.venue} {self.venue_symbol}: invalid bid/ask")
        if self.next_funding_time_ms is not None and (
            not math.isfinite(self.next_funding_time_ms) or self.next_funding_time_ms < 0
        ):
            raise ValueError("invalid next_funding_time_ms")


def clean_bid_ask(bid: Any, ask: Any) -> tuple[float | None, float | None]:
    """Parse a bid/ask pair; (None, None) unless both are finite, positive and bid <= ask."""
    try:
        b, a = float(bid), float(ask)
    except (TypeError, ValueError):
        return None, None
    if math.isfinite(b) and math.isfinite(a) and 0 < b <= a:
        return b, a
    return None, None


class VenueAdapter(Protocol):
    name: str

    def fetch(self) -> list[FundingQuote]: ...


def http_json(
    url: str,
    payload: Any = None,
    timeout: int = 30,
    attempts: int = 3,
    opener: Callable[..., Any] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Any:
    """GET, or POST when payload is given. Retries transport errors with backoff."""
    opener = opener or urllib.request.urlopen
    data = json.dumps(payload).encode() if payload is not None else None
    last: Exception | None = None
    for i in range(attempts):
        try:
            req = urllib.request.Request(url, headers=UA, data=data)
            with opener(req, timeout=timeout) as resp:
                return json.loads(resp.read())
        except Exception as exc:  # transport or decode
            last = exc
            if i < attempts - 1:
                sleep(2 ** i)
    raise RuntimeError(f"{url} failed after {attempts} attempts: {last}")

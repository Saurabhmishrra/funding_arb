from __future__ import annotations

import json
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

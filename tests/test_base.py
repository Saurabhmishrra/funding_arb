from __future__ import annotations

import dataclasses
import pytest
from funding_arb.venues.base import FundingQuote, http_json


def _q(**kw):
    base = dict(
        venue="hyperliquid",
        base="BTC",
        venue_symbol="BTC",
        multiplier=1,
        asset_class="crypto",
        apr=0.1095,
        native_rate=0.0000125,
        native_interval_s=3600,
        mark_price=77300.0,
        open_interest_usd=1e9,
        next_funding_time_ms=None,
        quoted_spread_bps=None,
        fetched_at=0.0,
    )
    base.update(kw)
    return FundingQuote(**base)


def test_funding_quote_is_frozen():
    q = _q()
    with pytest.raises(dataclasses.FrozenInstanceError):
        q.apr = 0.5


def test_http_json_retries_then_succeeds():
    calls = []

    def opener(req, timeout):
        calls.append(1)
        if len(calls) < 3:
            raise OSError("boom")

        class R:
            def read(self):
                return b'{"ok": true}'

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        return R()

    slept = []
    out = http_json("https://x.test", opener=opener, sleep=slept.append)
    assert out == {"ok": True}
    assert len(calls) == 3
    assert slept == [1, 2]


def test_http_json_raises_after_exhausting_attempts():
    def opener(req, timeout):
        raise OSError("always")

    with pytest.raises(RuntimeError, match="failed after 3 attempts"):
        http_json("https://x.test", opener=opener, sleep=lambda s: None)

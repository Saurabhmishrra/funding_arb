from __future__ import annotations

import dataclasses
import pytest
from funding_arb.venues.base import FundingQuote, clean_bid_ask, http_json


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


make_quote = _q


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


def _capturing_opener(seen, body=b'{"ok": true}'):
    def opener(req, timeout):
        seen["data"] = req.data
        seen["method"] = req.get_method()
        seen["url"] = req.full_url
        seen["headers"] = dict(req.header_items())

        class R:
            def read(self):
                return body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        return R()
    return opener


def test_post_request_carries_the_payload_as_a_body():
    """Hyperliquid is POST-only. Dropping data= would break that venue live while
    every offline test kept passing, because nothing exercised the POST branch."""
    import json as _json
    seen = {}
    out = http_json("https://x.test", payload={"type": "metaAndAssetCtxs"},
                    opener=_capturing_opener(seen))
    assert out == {"ok": True}
    assert seen["method"] == "POST"
    assert seen["data"], "POST request must carry a body"
    assert _json.loads(seen["data"]) == {"type": "metaAndAssetCtxs"}


def test_get_request_has_no_body():
    seen = {}
    http_json("https://x.test", opener=_capturing_opener(seen))
    assert seen["method"] == "GET"
    assert seen["data"] is None


def test_post_body_is_resent_on_every_retry():
    """A retry that loses the body would fail against a POST-only venue."""
    bodies = []

    def opener(req, timeout):
        bodies.append(req.data)
        if len(bodies) < 2:
            raise OSError("boom")

        class R:
            def read(self):
                return b'{"ok": true}'

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        return R()

    http_json("https://x.test", payload={"type": "meta"}, opener=opener,
              sleep=lambda s: None)
    assert len(bodies) == 2
    assert all(b == bodies[0] and b for b in bodies)


def test_clean_bid_ask_accepts_a_valid_quote():
    assert clean_bid_ask("99.5", "100") == (99.5, 100.0)


def test_bad_bid_ask_is_dropped():
    for bid, ask in [("101", "100"), ("0", "100"), (None, "100"), ("100", None),
                     ("nan", "1"), ("x", "1"), ("1", "inf")]:
        assert clean_bid_ask(bid, ask) == (None, None)


def test_quote_rejects_inconsistent_bid_ask():
    with pytest.raises(ValueError):
        make_quote(bid=2.0, ask=1.0)
    with pytest.raises(ValueError):
        make_quote(bid=1.0, ask=None)

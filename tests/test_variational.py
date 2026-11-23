from __future__ import annotations
from datetime import datetime, timezone
import pytest
from funding_arb.venues.variational import VariationalAdapter, FALLBACK_SPREAD_BPS

def test_funding_rate_is_used_annualized_not_scaled(variational_raw):
    quotes = VariationalAdapter().parse(variational_raw, now=0.0)
    btc = [q for q in quotes if q.base == "BTC"][0]
    assert btc.native_rate == pytest.approx(0.099809)
    assert btc.native_interval_s == 28800
    # the whole point: NOT multiplied by 1095, NOT divided by 100
    assert btc.apr == pytest.approx(0.099809)

def test_interval_is_not_applied_as_conversion(variational_raw):
    quotes = VariationalAdapter().parse(variational_raw, now=0.0)
    btc = [q for q in quotes if q.base == "BTC"][0]
    assert abs(btc.apr) < 1.0, "annualized BTC funding must not be a 100x+ number"

def test_corporate_names_classified_rwa(variational_raw):
    quotes = VariationalAdapter().parse(variational_raw, now=0.0)
    sndk = [q for q in quotes if q.base == "SNDK"]
    assert sndk and sndk[0].asset_class == "rwa"
    btc = [q for q in quotes if q.base == "BTC"][0]
    assert btc.asset_class == "crypto"

def test_missing_spread_falls_back_conservatively():
    raw = {"listings": [{"ticker": "FOO", "name": "Foo", "mark_price": "10",
                         "funding_rate": "0.05", "funding_interval_s": 28800,
                         "open_interest": {"long_open_interest": "100",
                                           "short_open_interest": "100"}}]}
    q = VariationalAdapter().parse(raw, now=0.0)[0]
    assert q.quoted_spread_bps == FALLBACK_SPREAD_BPS
    assert FALLBACK_SPREAD_BPS > 0, "a missing cost must never read as free"

def test_open_interest_is_usdc_and_reconciles_to_platform_total(variational_raw):
    quotes = VariationalAdapter().parse(variational_raw, now=0.0)
    btc = next(q for q in quotes if q.base == "BTC")
    assert btc.open_interest_usd == pytest.approx(150_548_143.44389677)
    # Platform counts taker and OLP sides; economic OI counts each contract once.
    assert sum(q.open_interest_usd for q in quotes) * 2 == pytest.approx(
        float(variational_raw["open_interest"]))


def test_fallback_spread_sits_at_or_above_the_observed_p90(variational_raw):
    """Measured off the committed payload rather than assumed.

    A fallback below the real distribution is optimistic, not conservative: it
    understates cost, which inflates net_apr and shortens breakeven_days on exactly
    the listings whose spread we could not measure. The previous 5.0 was exceeded by
    95.6% of real listings.
    """
    import math
    spreads = sorted(float(L["base_spread_bps"]) for L in variational_raw["listings"]
                     if L.get("base_spread_bps") is not None)
    n = len(spreads)
    p90 = spreads[min(n - 1, math.ceil(0.90 * n) - 1)]
    median = spreads[n // 2]
    assert FALLBACK_SPREAD_BPS >= p90, f"fallback under p90 ({p90:.2f} bps)"
    assert FALLBACK_SPREAD_BPS > median
    exceeding = sum(1 for s in spreads if s > FALLBACK_SPREAD_BPS) / n
    assert exceeding < 0.15, "fallback should be at the tail, not inside the body"

def test_listings_without_a_spread_are_the_ones_that_use_the_fallback(variational_raw):
    quotes = VariationalAdapter().parse(variational_raw, now=0.0)
    missing = {L["ticker"] for L in variational_raw["listings"]
               if L.get("base_spread_bps") is None}
    assert missing, "fixture should still exercise the fallback path"
    for q in quotes:
        if q.venue_symbol in missing:
            assert q.quoted_spread_bps == FALLBACK_SPREAD_BPS

QUOTE_T = datetime(2026, 9, 13, 21, 21, 30, 696284, tzinfo=timezone.utc).timestamp()

def test_size_1k_quote_becomes_bid_ask(variational_raw):
    btc = next(q for q in VariationalAdapter().parse(variational_raw, now=QUOTE_T + 10)
               if q.base == "BTC")
    assert (btc.bid, btc.ask) == (77345.06, 77353.78)

def test_quote_older_than_300s_is_dropped(variational_raw):
    btc = next(q for q in VariationalAdapter().parse(variational_raw, now=QUOTE_T + 301)
               if q.base == "BTC")
    assert (btc.bid, btc.ask) == (None, None)

def test_listing_without_quotes_has_no_bid_ask():
    raw = {"listings": [{"ticker": "FOO", "name": "Foo", "mark_price": "10",
                         "funding_rate": "0.05", "funding_interval_s": 28800,
                         "base_spread_bps": "10",
                         "open_interest": {"long_open_interest": "100",
                                           "short_open_interest": "100"}}]}
    q = VariationalAdapter().parse(raw, now=0.0)[0]
    assert (q.bid, q.ask) == (None, None)

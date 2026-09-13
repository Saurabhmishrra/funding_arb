from __future__ import annotations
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

def test_open_interest_averages_long_and_short(variational_raw):
    quotes = VariationalAdapter().parse(variational_raw, now=0.0)
    btc = [q for q in quotes if q.base == "BTC"][0]
    listing = [L for L in variational_raw["listings"] if L["ticker"] == "BTC"][0]
    expected = ((float(listing["open_interest"]["long_open_interest"])
                 + float(listing["open_interest"]["short_open_interest"])) / 2
                * float(listing["mark_price"]))
    assert btc.open_interest_usd == pytest.approx(expected)

from __future__ import annotations
import pytest
from funding_arb.venues.risex import RisexAdapter

def test_btc_apr_uses_hourly_constant(risex_raw):
    quotes = RisexAdapter().parse(risex_raw, now=0.0)
    btc = [q for q in quotes if q.base == "BTC"][0]
    assert btc.native_rate == pytest.approx(-3.39442964322e-07)
    assert btc.apr == pytest.approx(-3.39442964322e-07 * 8760)
    assert btc.native_interval_s == 3600

def test_dual_field_selfcheck_agrees(risex_raw):
    a = RisexAdapter()
    for m in risex_raw["data"]["markets"]:
        if not m.get("active"):
            continue
        if float(m["funding_rate_8h"]) == 0:
            continue
        assert a.selfcheck_ratio(m) == pytest.approx(1.0, rel=1e-6), m["display_name"]

def test_pair_notation_canonicalized(risex_raw):
    quotes = RisexAdapter().parse(risex_raw, now=0.0)
    assert "BTC" in {q.base for q in quotes}
    btc = [q for q in quotes if q.base == "BTC"][0]
    assert btc.venue_symbol == "BTC/USDC"

def test_inactive_markets_dropped():
    raw = {"data": {"markets": [
        {"display_name": "DEAD/USDC", "active": False, "mark_price": "1",
         "current_funding_rate": "0.1", "funding_rate_8h": "0.8",
         "funding_interval": "3600000000000", "next_funding_time": "0",
         "open_interest": "1"}]}}
    assert RisexAdapter().parse(raw, now=0.0) == []

def test_next_funding_time_converted_to_ms(risex_raw):
    quotes = RisexAdapter().parse(risex_raw, now=0.0)
    btc = [q for q in quotes if q.base == "BTC"][0]
    # API reports nanoseconds; we store milliseconds
    assert btc.next_funding_time_ms is not None
    assert 1e12 < btc.next_funding_time_ms < 1e13

def test_declared_category_becomes_asset_class(risex_raw):
    """RISEx tells us what each market is. We must use that, not guess from the ticker."""
    quotes = {q.base: q for q in RisexAdapter().parse(risex_raw, now=0.0)}
    assert quotes["BTC"].asset_class == "crypto"
    assert quotes["ETH"].asset_class == "crypto"
    for base in ("XAU", "XAG", "CL", "BZ"):          # category: commodity
        assert quotes[base].asset_class == "rwa", base
    for base in ("TSLA", "MSTR", "INTC", "SNDK"):    # category: stocks
        assert quotes[base].asset_class == "rwa", base
    for base in ("QQQ", "SPY", "DRAM", "KORU"):      # category: index_etf
        assert quotes[base].asset_class == "rwa", base

def test_no_active_market_is_left_unclassified(risex_raw):
    quotes = RisexAdapter().parse(risex_raw, now=0.0)
    assert quotes and all(q.asset_class in ("crypto", "rwa") for q in quotes)

def test_unrecognised_category_is_unknown_not_crypto():
    """A category RISEx invents later must fail closed, not read as tradeable crypto."""
    raw = {"data": {"markets": [
        {"display_name": "NEW/USDC", "active": True, "mark_price": "1",
         "current_funding_rate": "0.1", "funding_rate_8h": "0.8",
         "funding_interval": "3600000000000", "next_funding_time": "0",
         "open_interest": "1", "category": "prediction_market"}]}}
    assert RisexAdapter().parse(raw, now=0.0)[0].asset_class == "unknown"

def test_missing_category_is_unknown():
    raw = {"data": {"markets": [
        {"display_name": "NEW/USDC", "active": True, "mark_price": "1",
         "current_funding_rate": "0.1", "funding_rate_8h": "0.8",
         "funding_interval": "3600000000000", "next_funding_time": "0",
         "open_interest": "1"}]}}
    assert RisexAdapter().parse(raw, now=0.0)[0].asset_class == "unknown"

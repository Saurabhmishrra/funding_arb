from __future__ import annotations
import copy
import pytest
from funding_arb.venues.hyperliquid import HyperliquidAdapter

def test_btc_apr_uses_hourly_constant(hl_raw):
    quotes = HyperliquidAdapter().parse(hl_raw, now=123.0)
    btc = [q for q in quotes if q.base == "BTC"][0]
    assert btc.native_rate == pytest.approx(0.0000125)
    assert btc.native_interval_s == 3600
    assert btc.apr == pytest.approx(0.1095)          # 0.0000125 * 8760
    assert btc.venue == "hyperliquid"
    assert btc.fetched_at == 123.0

def test_delisted_markets_dropped(hl_raw):
    quotes = HyperliquidAdapter().parse(hl_raw, now=0.0)
    bases = {q.base for q in quotes}
    delisted = {a["name"] for a in hl_raw[0]["universe"] if a.get("isDelisted")}
    assert delisted, "fixture should contain delisted markets"
    assert not (bases & {d.upper() for d in delisted})

def test_k_prefixed_symbols_canonicalized(hl_raw):
    quotes = HyperliquidAdapter().parse(hl_raw, now=0.0)
    pepe = [q for q in quotes if q.base == "PEPE"]
    assert pepe, "kPEPE should canonicalize to base PEPE"
    assert pepe[0].multiplier == 1000
    assert pepe[0].venue_symbol == "kPEPE"

def test_open_interest_is_usd_notional(hl_raw):
    quotes = HyperliquidAdapter().parse(hl_raw, now=0.0)
    btc = [q for q in quotes if q.base == "BTC"][0]
    assert btc.open_interest_usd > 1e8   # BTC OI on HL is hundreds of millions USD

def test_asset_class_left_unknown_for_downstream_map(hl_raw):
    quotes = HyperliquidAdapter().parse(hl_raw, now=0.0)
    assert all(q.asset_class == "unknown" for q in quotes)

def test_impact_prices_become_bid_ask(hl_raw):
    btc = next(q for q in HyperliquidAdapter().parse(hl_raw, now=0.0) if q.base == "BTC")
    assert (btc.bid, btc.ask) == (77385.0, 77386.0)

def test_missing_impact_prices_leave_bid_ask_empty(hl_raw):
    raw = copy.deepcopy(hl_raw)
    raw[1][0].pop("impactPxs")            # index 0 is BTC
    btc = next(q for q in HyperliquidAdapter().parse(raw, now=0.0) if q.base == "BTC")
    assert (btc.bid, btc.ask) == (None, None)

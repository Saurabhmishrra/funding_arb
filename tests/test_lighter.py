from __future__ import annotations
import pytest
from funding_arb.venues.lighter import LighterAdapter, EIGHT_HOUR_TO_APR

def test_eth_apr_uses_eight_hour_constant(lighter_funding_raw, lighter_books_raw):
    quotes = LighterAdapter().parse(lighter_funding_raw, lighter_books_raw, now=0.0)
    eth = [q for q in quotes if q.base == "ETH"][0]
    assert eth.native_rate == pytest.approx(9.6e-05)
    assert eth.native_interval_s == 28800
    assert eth.apr == pytest.approx(9.6e-05 * 1095)   # ~0.10512
    assert EIGHT_HOUR_TO_APR == 1095

def test_only_lighter_rows_become_quotes(lighter_funding_raw, lighter_books_raw):
    quotes = LighterAdapter().parse(lighter_funding_raw, lighter_books_raw, now=0.0)
    assert all(q.venue == "lighter" for q in quotes)
    # fixture contains binance/bybit/hyperliquid rows that must not leak in
    exchanges = {r["exchange"] for r in lighter_funding_raw["funding_rates"]}
    assert {"binance", "bybit", "hyperliquid"} <= exchanges
    assert len(quotes) < len(lighter_funding_raw["funding_rates"])

def test_reference_rates_expose_other_exchanges(lighter_funding_raw):
    refs = LighterAdapter().reference_rates(lighter_funding_raw)
    assert "hyperliquid" in refs and "binance" in refs
    # Binance BTC 8h rate sits at the classic 0.01%/8h floor
    assert refs["binance"]["BTC"] == pytest.approx(9.134e-05 * 1095, rel=1e-6)

def test_mark_and_oi_joined_from_orderbooks(lighter_funding_raw, lighter_books_raw):
    quotes = LighterAdapter().parse(lighter_funding_raw, lighter_books_raw, now=0.0)
    btc = [q for q in quotes if q.base == "BTC"][0]
    assert btc.mark_price > 1000
    assert btc.open_interest_usd > 1e6

def test_symbol_missing_from_orderbooks_is_skipped(lighter_funding_raw):
    empty_books = {"order_book_details": []}
    quotes = LighterAdapter().parse(lighter_funding_raw, empty_books, now=0.0)
    assert quotes == []

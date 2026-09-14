from __future__ import annotations
import pytest
from funding_arb.venues.lighter import (LighterAdapter, EIGHT_HOUR_TO_APR,
                                        taker_fee_fraction)

def test_eth_apr_uses_eight_hour_constant(lighter_funding_raw, lighter_books_raw):
    quotes = LighterAdapter().parse(lighter_funding_raw, lighter_books_raw, now=0.0)
    eth = [q for q in quotes if q.base == "ETH"][0]
    assert eth.native_rate == pytest.approx(9.6e-05)
    assert eth.native_interval_s == 3600
    assert eth.rate_basis_s == 28800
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


def _book(**over):
    b = {"symbol": "BTC", "mark_price": "100", "open_interest": "10",
         "taker_fee": "0.0000", "is_taker_fee_enabled": True,
         "maker_fee": "0.0000", "is_maker_fee_enabled": True}
    b.update(over)
    return b

def test_live_taker_fee_is_read_as_a_percentage():
    """Lighter quotes fees in percent: "0.0280" is its published 0.0280% taker fee.

    Reading it as a raw fraction would overstate the cost by 100x (2.8% a side).
    """
    assert taker_fee_fraction(_book(taker_fee="0.0280")) == pytest.approx(0.000280)
    assert taker_fee_fraction(_book(taker_fee="0.0000")) == 0.0

def test_disabled_taker_fee_flag_is_respected():
    assert taker_fee_fraction(_book(taker_fee="0.0280", is_taker_fee_enabled=False)) == 0.0

def test_missing_fee_fields_are_unknown_not_zero():
    b = _book(); del b["is_taker_fee_enabled"]
    assert taker_fee_fraction(b) is None
    b = _book(); del b["taker_fee"]
    assert taker_fee_fraction(b) is None
    assert taker_fee_fraction(_book(taker_fee="n/a")) is None

def test_quotes_carry_the_live_taker_fee(lighter_funding_raw, lighter_books_raw):
    quotes = LighterAdapter().parse(lighter_funding_raw, lighter_books_raw, now=0.0)
    assert quotes
    # every market on the committed payload quotes 0.0000 with fees enabled
    assert all(q.taker_fee == 0.0 for q in quotes)
    assert all(q.taker_fee is not None for q in quotes), "fee must be read, not discarded"

def test_a_flipped_fee_reaches_the_cost_model(lighter_funding_raw, lighter_books_raw):
    """End-to-end guard: raise the fee in the payload, the leg cost must move."""
    import copy
    from funding_arb.costs import leg_cost
    books = copy.deepcopy(lighter_books_raw)
    for row in books["order_book_details"]:
        row["taker_fee"] = "0.0280"
    quotes = LighterAdapter().parse(lighter_funding_raw, books, now=0.0)
    assert quotes
    assert all(leg_cost(q) == pytest.approx(0.000280) for q in quotes)

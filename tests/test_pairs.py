from __future__ import annotations
import pytest
from funding_arb.pairs import enumerate_pairs, SpreadRow, MIRROR_EPS
from funding_arb.venues.base import FundingQuote

def _q(venue, base, apr, mult=1, sym=None):
    return FundingQuote(venue=venue, base=base, venue_symbol=sym or base, multiplier=mult,
                        asset_class="crypto", apr=apr, native_rate=apr,
                        native_interval_s=3600, mark_price=100.0, open_interest_usd=1e9,
                        next_funding_time_ms=None, quoted_spread_bps=None, fetched_at=0.0)

def test_short_leg_is_the_higher_apr_venue():
    rows = enumerate_pairs([_q("hyperliquid", "BTC", 0.10), _q("risex", "BTC", -0.02)])
    assert len(rows) == 1
    r = rows[0]
    assert r.short_venue == "hyperliquid"   # you SHORT where longs pay most
    assert r.long_venue == "risex"
    assert r.gross_apr == pytest.approx(0.12)

def test_sign_convention_holds_when_order_reversed():
    rows = enumerate_pairs([_q("risex", "BTC", -0.02), _q("hyperliquid", "BTC", 0.10)])
    assert rows[0].short_venue == "hyperliquid"

def test_gross_apr_is_never_negative():
    rows = enumerate_pairs([_q("a", "X", -0.5), _q("b", "X", -0.9)])
    assert rows[0].gross_apr >= 0

def test_k_and_thousand_prefixed_contracts_pair_up():
    rows = enumerate_pairs([
        _q("hyperliquid", "PEPE", 0.30, mult=1000, sym="kPEPE"),
        _q("lighter", "PEPE", 0.05, mult=1000, sym="1000PEPE"),
    ])
    assert len(rows) == 1
    assert rows[0].base == "PEPE"
    assert rows[0].short_quote.venue_symbol == "kPEPE"

def test_identical_rates_flagged_mirrored():
    rows = enumerate_pairs([_q("hyperliquid", "X", 0.05), _q("variational", "X", 0.05)])
    assert rows[0].mirrored is True
    assert rows[0].gross_apr < MIRROR_EPS

def test_all_venue_combinations_enumerated():
    quotes = [_q(v, "BTC", i * 0.01) for i, v in
              enumerate(["hyperliquid", "lighter", "variational", "risex"])]
    rows = enumerate_pairs(quotes)
    assert len(rows) == 6      # C(4,2)

def test_symbol_on_one_venue_produces_no_row():
    assert enumerate_pairs([_q("hyperliquid", "LONELY", 0.5)]) == []

def test_else_branch_when_later_venue_has_higher_apr():
    # After sorting by venue name, 'lighter' (lower APR) comes before 'risex' (higher APR).
    # The ternary's else branch must execute to correctly assign risex as short_venue.
    rows = enumerate_pairs([_q("lighter", "ETH", 0.02), _q("risex", "ETH", 0.08)])
    assert len(rows) == 1
    r = rows[0]
    assert r.short_venue == "risex"    # higher APR, must be short
    assert r.long_venue == "lighter"   # lower APR, must be long
    assert r.gross_apr == pytest.approx(0.06)

def test_same_venue_quotes_never_pair():
    """itertools.combinations does not know about venues. Two listings of one base
    on one venue (RISEx ships a deprecated DOGE/USDC beside the live one, and
    canon_symbol reduces both to DOGE) is not a cross-venue arb."""
    rows = enumerate_pairs([_q("risex", "DOGE", 0.10), _q("risex", "DOGE", 0.02)])
    assert rows == []

def test_same_venue_duplicate_does_not_pollute_real_pairs():
    rows = enumerate_pairs([_q("risex", "DOGE", 0.10), _q("risex", "DOGE", 0.02),
                            _q("lighter", "DOGE", 0.01)])
    assert len(rows) == 2
    for r in rows:
        assert r.short_venue != r.long_venue
    assert {(r.short_venue, r.long_venue) for r in rows} == {("risex", "lighter")}

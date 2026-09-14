from __future__ import annotations
import pytest
from funding_arb.costs import leg_cost, round_trip_cost, TAKER_FEE
from funding_arb.venues.base import FundingQuote

def _q(venue, spread_bps=None):
    return FundingQuote(venue=venue, base="BTC", venue_symbol="BTC", multiplier=1,
                        asset_class="crypto", apr=0.1, native_rate=0.0,
                        native_interval_s=3600, mark_price=1.0, open_interest_usd=1e9,
                        next_funding_time_ms=None, quoted_spread_bps=spread_bps,
                        fetched_at=0.0)

def test_fee_venue_costs_are_the_taker_fee():
    assert leg_cost(_q("hyperliquid")) == pytest.approx(0.00045)
    assert leg_cost(_q("risex")) == pytest.approx(0.00030)

def test_lighter_is_zero_fee():
    assert leg_cost(_q("lighter")) == 0.0
    assert TAKER_FEE["lighter"] == 0.0

def test_variational_cost_is_its_quoted_spread():
    assert leg_cost(_q("variational", spread_bps=1.08)) == pytest.approx(1.08 / 1e4)

def test_variational_without_spread_is_not_free():
    cost = leg_cost(_q("variational", spread_bps=None))
    assert cost > 0, "a missing spread must never be treated as zero cost"

def test_round_trip_charges_both_legs_twice():
    rt = round_trip_cost(_q("lighter"), _q("hyperliquid"))
    assert rt == pytest.approx((0.0 + 0.00045) * 2)   # 9 bps

def test_known_pair_round_trips():
    assert round_trip_cost(_q("lighter"), _q("risex")) == pytest.approx(0.0006)
    assert round_trip_cost(_q("hyperliquid"), _q("risex")) == pytest.approx(0.0015)

def test_unknown_venue_raises_rather_than_defaulting_to_zero():
    with pytest.raises(KeyError):
        leg_cost(_q("some_new_dex"))

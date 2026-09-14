"""Adversarial cases discovered in the funding logic audit, 2026-09-14."""
import copy

import pytest

from funding_arb.calibrate import calibrate
from funding_arb.cli import collect, main
from funding_arb.costs import round_trip_cost
from funding_arb.normalize import canon_symbol, classify_from_name
from funding_arb.pairs import enumerate_pairs
from funding_arb.rank import drop_stale, rank
from funding_arb.venues.base import FundingQuote
from funding_arb.venues.lighter import LighterAdapter
from funding_arb.venues.risex import RisexAdapter
from funding_arb.venues.variational import VariationalAdapter


def quote(venue="lighter", **changes):
    fields = dict(venue=venue, base="BTC", venue_symbol="BTC", multiplier=1,
                  asset_class="crypto", apr=0.1, native_rate=0.1,
                  native_interval_s=3600, mark_price=100, open_interest_usd=1e6,
                  next_funding_time_ms=None, quoted_spread_bps=None, fetched_at=1000)
    fields.update(changes)
    return FundingQuote(**fields)


@pytest.mark.parametrize("flag", ["--hold-days", "--min-oi", "--max-age"])
@pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
def test_cli_nonfinite_arguments_never_fetch(flag, value, monkeypatch):
    monkeypatch.setattr("funding_arb.cli.ADAPTERS", lambda: pytest.fail("must not fetch"))
    assert main([f"{flag}={value}", "--no-snapshot"]) == 2


@pytest.mark.parametrize("field", ["apr", "native_rate", "mark_price",
                                   "fetched_at", "open_interest_usd", "taker_fee",
                                   "quoted_spread_bps"])
@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_nonfinite_market_values_cannot_become_signals(field, value):
    with pytest.raises(ValueError):
        quote(**{field: value})


def test_zero_price_rejected():
    with pytest.raises(ValueError):
        quote(mark_price=0)


def test_market_divergence_and_negative_binance_are_not_unit_errors():
    qs = [quote("hyperliquid", native_rate=0.1, rate_basis_s=31536000)]
    qs += [quote("variational", native_rate=-2, apr=-2, rate_basis_s=31536000)]
    refs = {"binance": {"BTC": -0.2}, "hyperliquid": {"BTC": 0.5}}
    report = calibrate(qs, refs)
    assert report.ok
    assert report.warnings


def test_real_economic_divergence_across_five_assets_does_not_abort():
    qs = [quote(venue, base=base, apr=rate, native_rate=rate, rate_basis_s=31536000)
          for base in ["A", "B", "C", "D", "E"]
          for venue, rate in [("hyperliquid", 0.1), ("variational", 1.0)]]
    report = calibrate(qs, {})
    assert report.ok and any("variational" in w for w in report.warnings)


def test_no_estimated_profit_before_both_legs_can_settle():
    qs = [quote(apr=1), quote("risex", apr=0)]
    result = rank(enumerate_pairs(qs), hold_days=0.01, now_ms=0)[0]
    assert not result.passes and result.reject_reason.startswith("TIMING")


def test_risex_cache_age_survives_a_new_fetch(risex_raw):
    cached = float(risex_raw["data"]["cached_at"])
    qs = RisexAdapter().parse(risex_raw, now=cached + 600)
    assert qs and qs[0].fetched_at == cached
    kept, dropped = drop_stale(qs, now=cached + 600)
    assert not kept and dropped == ["risex"]


@pytest.mark.parametrize("field", ["reduce_only", "post_only"])
def test_risex_nonentry_markets_excluded(risex_raw, field):
    raw = copy.deepcopy(risex_raw)
    for m in raw["data"]["markets"]:
        m[field] = True
    assert RisexAdapter().parse(raw, now=0) == []


@pytest.mark.parametrize("restriction", ["inactive", "spot", "reduce_only"])
def test_lighter_nonentry_markets_excluded(lighter_funding_raw, lighter_books_raw, restriction):
    books = copy.deepcopy(lighter_books_raw)
    for book in books["order_book_details"]:
        if restriction == "inactive":
            book["status"] = "inactive"
        elif restriction == "spot":
            book["market_type"] = "spot"
        else:
            book.setdefault("market_config", {})["force_reduce_only"] = True
    assert LighterAdapter().parse(lighter_funding_raw, books, 0) == []


def test_base_spread_matches_full_bid_ask_width(variational_raw):
    btc = next(x for x in variational_raw["listings"] if x["ticker"] == "BTC")
    bid, ask = (float(btc["quotes"]["base"][side]) for side in ("bid", "ask"))
    observed_rt = (ask - bid) / ((ask + bid) / 2)
    q = next(q for q in VariationalAdapter().parse(variational_raw, 0) if q.base == "BTC")
    assert round_trip_cost(q, quote()) == pytest.approx(observed_rt, rel=0.01)


def test_empty_venue_is_reported():
    class Empty:
        name = "risex"
        def fetch(self):
            return []
    qs, _, failed, _ = collect([Empty()], strict=False)
    assert qs == [] and failed == ["risex"]


def test_k_alias_works_with_pair_suffix():
    assert canon_symbol("kPEPE/USDC") == ("PEPE", 1000)


@pytest.mark.parametrize("name", ["OpenAI", "Anthropic", "JPMorgan Chase & Co.", "Novo Nordisk A/S"])
def test_observed_equity_names_do_not_become_crypto(name):
    assert classify_from_name("X", name) == "rwa"

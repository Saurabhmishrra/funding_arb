from __future__ import annotations
import pytest
from funding_arb.pairs import enumerate_pairs
from funding_arb.rank import rank, drop_stale, SUSPECT_APR
from funding_arb.venues.base import FundingQuote

NOW_MS = 1_789_336_800_000

def _q(venue, base, apr, oi=1e9, cls="crypto", interval=3600, nft=None, spread=None):
    return FundingQuote(venue=venue, base=base, venue_symbol=base, multiplier=1,
                        asset_class=cls, apr=apr, native_rate=apr,
                        native_interval_s=interval, mark_price=100.0,
                        open_interest_usd=oi, next_funding_time_ms=nft,
                        quoted_spread_bps=spread, fetched_at=0.0)

def _rank(quotes, **kw):
    kw.setdefault("now_ms", NOW_MS)
    return rank(enumerate_pairs(quotes), **kw)

def test_breakeven_and_net_match_hand_computation():
    # lighter/risex round trip = (0 + 0.0003) * 2 = 0.0006
    out = _rank([_q("lighter", "X", 0.12), _q("risex", "X", 0.00)], hold_days=7.0)
    r = out[0]
    assert r.rt_cost == pytest.approx(0.0006)
    assert r.breakeven_days == pytest.approx(365 * 0.0006 / 0.12)      # 1.825
    assert r.net_apr == pytest.approx(0.12 - 365 * 0.0006 / 7.0)       # ~0.08871

def test_sorted_by_net_apr_descending():
    out = _rank([_q("lighter", "A", 0.50), _q("risex", "A", 0.0),
                 _q("lighter", "B", 0.10), _q("risex", "B", 0.0)])
    passing = [r for r in out if r.passes]
    assert passing[0].row.base == "A"
    assert passing[0].net_apr > passing[1].net_apr

def test_timing_tag_when_breakeven_shorter_than_slow_leg():
    # hourly leg vs 8h leg, huge spread -> breakeven far under one 8h settlement
    out = _rank([_q("risex", "X", 1.40, interval=3600),
                 _q("lighter", "X", 0.0, interval=28800)])
    r = out[0]
    assert r.breakeven_days < r.min_hold_days
    assert "TIMING" in r.tags
    assert r.passes is True  # tags annotate without gating

def test_no_timing_tag_when_breakeven_exceeds_settlement():
    out = _rank([_q("hyperliquid", "X", 0.05, interval=3600),
                 _q("risex", "X", 0.0, interval=3600)])
    assert "TIMING" not in out[0].tags

def test_min_hold_uses_next_funding_time_when_known():
    nft = NOW_MS + 2 * 3600 * 1000          # 2 hours out
    out = _rank([_q("risex", "X", 0.5, interval=3600, nft=nft),
                 _q("hyperliquid", "X", 0.0, interval=3600)])
    assert out[0].min_hold_days == pytest.approx(2 / 24, rel=1e-3)

def test_thin_leg_is_gated_out():
    out = _rank([_q("lighter", "X", 0.5, oi=1_000), _q("risex", "X", 0.0, oi=1e9)],
                min_oi_usd=250_000.0)
    assert "THIN" in out[0].tags
    assert out[0].passes is False
    assert "THIN" in (out[0].reject_reason or "")

def test_rwa_excluded_by_default_and_included_on_request():
    quotes = [_q("lighter", "SNDK", 1.4, cls="rwa"), _q("risex", "SNDK", 0.0, cls="rwa")]
    assert _rank(quotes)[0].passes is False
    assert _rank(quotes, include_rwa=True)[0].passes is True

def test_unknown_class_excluded_by_default():
    quotes = [_q("lighter", "WIF", 0.4, cls="unknown"), _q("risex", "WIF", 0.0, cls="unknown")]
    assert _rank(quotes)[0].passes is False
    # Flag enables non-crypto (both "unknown" and "rwa"): spec mandate per project definition
    assert _rank(quotes, include_rwa=True)[0].passes is True

def test_suspect_tag_on_absurd_spread():
    out = _rank([_q("lighter", "X", SUSPECT_APR + 1.0), _q("risex", "X", 0.0)])
    assert "SUSPECT" in out[0].tags
    assert out[0].passes is True  # tags annotate without gating

def test_zero_leg_tagged():
    out = _rank([_q("lighter", "X", 0.4), _q("risex", "X", 0.0)])
    assert "ZERO_LEG" in out[0].tags
    assert out[0].passes is True  # tags annotate without gating

def test_mirrored_rows_never_pass():
    out = _rank([_q("hyperliquid", "X", 0.05), _q("variational", "X", 0.05, spread=1.0)])
    assert "MIRRORED" in out[0].tags
    assert out[0].passes is False

def test_negative_net_does_not_pass():
    # tiny spread, expensive pair -> net negative at 7d
    out = _rank([_q("hyperliquid", "X", 0.001), _q("risex", "X", 0.0)], hold_days=7.0)
    assert out[0].net_apr < 0
    assert out[0].passes is False

def test_stale_venue_is_dropped_and_named():
    import dataclasses
    fresh = _q("lighter", "X", 0.1)
    stale = dataclasses.replace(_q("risex", "X", 0.0), fetched_at=0.0)
    fresh = dataclasses.replace(fresh, fetched_at=1000.0)
    kept, dropped = drop_stale([fresh, stale], now=1000.0, max_age_s=120.0)
    assert dropped == ["risex"]
    assert [q.venue for q in kept] == ["lighter"]

def test_fresh_venues_all_kept():
    import dataclasses
    qs = [dataclasses.replace(_q("lighter", "X", 0.1), fetched_at=990.0),
          dataclasses.replace(_q("risex", "X", 0.0), fetched_at=1000.0)]
    kept, dropped = drop_stale(qs, now=1000.0, max_age_s=120.0)
    assert dropped == []
    assert len(kept) == 2

def test_stale_drop_is_whole_venue_not_single_quote():
    import dataclasses
    qs = [dataclasses.replace(_q("risex", "A", 0.1), fetched_at=0.0),
          dataclasses.replace(_q("risex", "B", 0.2), fetched_at=1000.0)]
    kept, dropped = drop_stale(qs, now=1000.0, max_age_s=120.0)
    assert dropped == ["risex"]
    assert kept == []

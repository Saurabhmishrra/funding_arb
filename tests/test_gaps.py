from __future__ import annotations

import json
import pathlib
from collections import defaultdict

import pytest

from funding_arb.gaps import build_gaps

R1903, R1933, R2054 = "b56a2bddb3db", "8bbf6fe07c17", "ba0c6b3359eb"

RUNS: dict = defaultdict(list)
for _line in (pathlib.Path(__file__).parent / "fixtures" / "ace_2026-11-22_runs.jsonl").read_text().splitlines():
    _rec = json.loads(_line)
    RUNS[_rec["run_id"]].append(_rec)


def rec(short, long, base="X", tags=(), oi=100000.0):
    """Synthetic record. Each leg: venue, mark, apr; optional bid, ask, mult, interval, symbol."""
    out = {
        "schema_version": 2,
        "run_id": "synthetic",
        "base": base,
        "min_oi_usd": oi,
        "tags": list(tags),
    }
    for prefix, leg in (("short", short), ("long", long)):
        out.update({
            f"{prefix}_venue": leg["venue"],
            f"{prefix}_symbol": leg.get("symbol", base),
            f"{prefix}_multiplier": leg.get("mult", 1),
            f"{prefix}_apr": leg.get("apr", 0.0),
            f"{prefix}_native_interval_s": leg.get("interval", 3600),
            f"{prefix}_mark": leg["mark"],
            f"{prefix}_bid": leg.get("bid"),
            f"{prefix}_ask": leg.get("ask"),
        })
    return out


def leg(venue, mark, **kw):
    return {"venue": venue, "mark": mark, **kw}


def test_ace_1933_gap_on_marks_with_no_funding_cost():
    r = build_gaps(RUNS[R1933], [RUNS[R1903]])["rows"][0]
    assert (r["base"], r["buy_venue"], r["sell_venue"]) == ("ACE", "hyperliquid", "variational")
    assert r["gap_pct"] == pytest.approx(11.43, abs=0.05)
    assert r["mark"] is True and r["funding"] == "none" and r["hours"] is None


def test_ace_2054_funding_eats_gap_and_interval_flag():
    r = build_gaps(RUNS[R2054], [RUNS[R1903], RUNS[R1933]])["rows"][0]
    assert (r["buy_venue"], r["sell_venue"]) == ("hyperliquid", "variational")
    assert r["gap_pct"] == pytest.approx(9.97, abs=0.05)
    assert (r["buy_rate_h"], r["sell_rate_h"], r["net_h"]) == pytest.approx((-0.5, -2.0, -1.5))
    assert r["hours"] == pytest.approx(6.65, abs=0.05) and r["funding"] == "eats"
    assert {"venue": "variational", "was_h": 4, "now_h": 1} in r["intervals"]
    assert r["screen"] == "SUSPECT" and r["thin"] is True


def test_bid_ask_used_when_present():
    r = build_gaps([rec(
        leg("variational", 103.5, bid=103.0, ask=104.0),
        leg("hyperliquid", 99.5, bid=99.0, ask=100.0),
    )], [])["rows"][0]
    assert (r["buy_venue"], r["buy_px"], r["sell_venue"], r["sell_px"]) == (
        "hyperliquid", 100.0, "variational", 103.0)
    assert r["gap_pct"] == pytest.approx(3.0) and r["mark"] is False


def test_orientation_does_not_change_the_answer():
    a = leg("variational", 103.5, bid=103.0, ask=104.0, apr=8.76)
    b = leg("hyperliquid", 99.5, bid=99.0, ask=100.0, apr=-8.76)
    r1 = build_gaps([rec(a, b)], [])["rows"][0]
    r2 = build_gaps([rec(b, a)], [])["rows"][0]
    for k in ("buy_venue", "buy_px", "sell_venue", "sell_px", "gap_pct", "net_h", "funding"):
        assert r1[k] == r2[k]


def test_multiplier_normalised():
    out = build_gaps([rec(
        leg("hyperliquid", 0.0100, mult=1000),
        leg("lighter", 0.0000100),
    )], [])
    assert out["rows"] == []
    assert out["different_products"] == []
    # normalised per-unit prices 0.0000100 vs 0.0000103: a real 3% gap
    r = build_gaps([rec(
        leg("hyperliquid", 0.0103, mult=1000),
        leg("lighter", 0.0000100),
    )], [])["rows"][0]
    assert (r["buy_venue"], r["sell_venue"]) == ("lighter", "hyperliquid")
    assert r["buy_px"] == pytest.approx(0.0000100)
    assert r["sell_px"] == pytest.approx(0.0000103)
    assert r["gap_pct"] == pytest.approx(3.0)


def test_overlapping_quotes_are_not_a_gap():
    out = build_gaps([rec(
        leg("variational", 101.0, bid=99.0, ask=101.0),
        leg("hyperliquid", 101.0, bid=100.0, ask=102.0),
    )], [])
    assert out["rows"] == []


def _pair(base, gap_pct):
    return rec(leg("variational", 100 * (1 + gap_pct / 100), apr=1.0), leg("hyperliquid", 100.0), base=base)


def test_threshold_cap_and_order():
    recs = [_pair(f"C{i}", 0.6 + i * 0.1) for i in range(20)] + [_pair("LOW", 0.4)]
    rows = build_gaps(recs, [])["rows"]
    assert len(rows) == 15
    gaps = [r["gap_pct"] for r in rows]
    assert gaps == sorted(gaps, reverse=True)
    assert "LOW" not in {r["base"] for r in rows}


def test_mismatch_pair_does_not_hide_real_pair():
    out = build_gaps([
        rec(leg("variational", 1000.0), leg("lighter", 100.0)),
        rec(leg("hyperliquid", 105.0), leg("lighter", 100.0)),
    ], [])
    assert [(r["base"], round(r["gap_pct"])) for r in out["rows"]] == [("X", 5)]
    assert [(d["base"], round(d["gap_pct"])) for d in out["different_products"]] == [("X", 900)]


def test_one_row_per_coin_counts_other_pairs():
    out = build_gaps([
        rec(leg("variational", 103.0), leg("hyperliquid", 100.0)),
        rec(leg("lighter", 102.8), leg("hyperliquid", 100.0)),
        rec(leg("variational", 103.0), leg("lighter", 102.8)),
    ], [])
    assert len(out["rows"]) == 1
    r = out["rows"][0]
    assert r["gap_pct"] == pytest.approx(3.0)
    assert r["other_pairs"] == 1


def test_funding_pays_you_too():
    r = build_gaps([rec(
        leg("variational", 103.0, apr=8.76),
        leg("hyperliquid", 100.0, apr=-17.52),
    )], [])["rows"][0]
    assert r["net_h"] == pytest.approx(0.3)
    assert r["funding"] == "pays" and r["hours"] is None


def test_interval_flag_needs_an_earlier_run_with_the_coin():
    earlier = [[rec(leg("variational", 103.0, interval=14400), leg("hyperliquid", 100.0), base="OTHER")]]
    r = build_gaps([rec(leg("variational", 103.0), leg("hyperliquid", 100.0))], earlier)["rows"][0]
    assert r["intervals"] == []


def test_records_missing_prices_are_skipped():
    bad = rec(leg("variational", 103.0), leg("hyperliquid", 100.0), base="BAD")
    del bad["short_mark"]
    good = rec(leg("variational", 103.0), leg("hyperliquid", 100.0))
    out = build_gaps([bad, good], [])
    assert [r["base"] for r in out["rows"]] == ["X"]

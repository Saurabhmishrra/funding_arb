from __future__ import annotations
import json
from funding_arb.pairs import enumerate_pairs
from funding_arb.rank import rank
from funding_arb.store import append_snapshot, row_to_record
from funding_arb.venues.base import FundingQuote

NOW_MS = 1_789_336_800_000

def _q(venue, apr):
    return FundingQuote(venue=venue, base="BTC", venue_symbol="BTC", multiplier=1,
                        asset_class="crypto", apr=apr, native_rate=apr,
                        native_interval_s=3600, mark_price=77_300.0,
                        open_interest_usd=1e9, next_funding_time_ms=None,
                        quoted_spread_bps=None, fetched_at=0.0)

def _rows():
    return rank(enumerate_pairs([_q("lighter", 0.12), _q("risex", 0.0)]), now_ms=NOW_MS)

def test_record_carries_the_audit_fields():
    rec = row_to_record(_rows()[0], run_id="r1")
    for key in ("run_id", "base", "short_venue", "long_venue", "gross_apr",
                "rt_cost", "net_apr", "breakeven_days", "min_hold_days",
                "tags", "passes", "short_native_rate", "long_native_rate",
                "short_native_interval_s", "long_native_interval_s"):
        assert key in rec, key
    assert rec["run_id"] == "r1"
    assert rec["short_venue"] == "lighter"

def test_append_creates_month_file_and_is_appendable(tmp_path):
    p1 = append_snapshot(_rows(), run_id="r1", root=tmp_path)
    assert p1.exists() and p1.name.endswith(".jsonl")
    assert p1.parent.name == "snapshots"
    p2 = append_snapshot(_rows(), run_id="r2", root=tmp_path)
    assert p1 == p2
    lines = p1.read_text().strip().splitlines()
    assert len(lines) == 2
    assert {json.loads(l)["run_id"] for l in lines} == {"r1", "r2"}

def test_every_line_is_valid_json(tmp_path):
    path = append_snapshot(_rows(), run_id="r1", root=tmp_path)
    for line in path.read_text().strip().splitlines():
        json.loads(line)

def test_rejected_rows_are_persisted_too(tmp_path):
    rows = rank(enumerate_pairs([_q("hyperliquid", 0.001), _q("risex", 0.0)]), now_ms=NOW_MS)
    assert rows[0].passes is False
    path = append_snapshot(rows, run_id="r1", root=tmp_path)
    rec = json.loads(path.read_text().strip().splitlines()[0])
    assert rec["passes"] is False
    assert rec["reject_reason"]

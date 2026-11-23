from __future__ import annotations
import json
from funding_arb.pairs import enumerate_pairs
from funding_arb.rank import rank
from funding_arb.store import append_snapshot, row_to_record
from funding_arb.venues.base import FundingQuote

NOW_MS = 1_789_336_800_000

def _q(venue, apr, **kw):
    return FundingQuote(venue=venue, base="BTC", venue_symbol="BTC", multiplier=1,
                        asset_class="crypto", apr=apr, native_rate=apr,
                        native_interval_s=3600, mark_price=77_300.0,
                        open_interest_usd=1e9, next_funding_time_ms=None,
                        quoted_spread_bps=None, fetched_at=0.0, **kw)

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

def test_mirrored_row_breakeven_infinity_converts_to_none(tmp_path):
    """Mirrored row (equal APR on both legs) has infinite breakeven_days in memory,
    but must be None in JSON to avoid bare Infinity."""
    rows = rank(enumerate_pairs([_q("lighter", 0.05), _q("risex", 0.05)]), now_ms=NOW_MS)
    assert rows[0].breakeven_days == float("inf"), "Mirrored row should have infinite breakeven_days"
    path = append_snapshot(rows, run_id="r1", root=tmp_path)
    rec = json.loads(path.read_text().strip().splitlines()[0])
    assert rec["breakeven_days"] is None, "Infinity must be converted to None for valid JSON"

def test_strict_json_parsing_with_mirrored_rows(tmp_path):
    """Verify JSON validity with strict constant parsing (catches Infinity, NaN).
    Must pass for both normal and mirrored rows."""
    def _strict(c):
        raise ValueError(f"invalid JSON constant: {c}")

    # Test with normal rows (should always pass)
    path = append_snapshot(_rows(), run_id="r1", root=tmp_path)
    for line in path.read_text().strip().splitlines():
        json.loads(line, parse_constant=_strict)

    # Test with mirrored rows (catches if infinity→None conversion fails)
    rows = rank(enumerate_pairs([_q("lighter", 0.05), _q("risex", 0.05)]), now_ms=NOW_MS)
    path = append_snapshot(rows, run_id="r2", root=tmp_path)
    for line in path.read_text().strip().splitlines():
        json.loads(line, parse_constant=_strict)

def test_month_bucket_is_utc_not_local_time(tmp_path, monkeypatch):
    """row_to_record stamps ts as a UTC epoch, so the month bucket must be UTC too.

    With local time, rows written within a day either side of a month boundary land
    in the wrong month's file and any later persistence study silently mis-buckets
    them.
    """
    import calendar, time as _time
    import funding_arb.store as store

    # 2026-10-01 03:00 UTC — still 2026-09-30 in any US timezone
    epoch = calendar.timegm((2026, 10, 1, 3, 0, 0, 0, 0, 0))

    class _FrozenTime:
        @staticmethod
        def gmtime(secs=None):
            return _time.gmtime(epoch)

        @staticmethod
        def localtime(secs=None):
            return _time.localtime(epoch)

        @staticmethod
        def strftime(fmt, t=None):
            assert t is not None, "bucket must come from an explicit UTC time tuple"
            return _time.strftime(fmt, t)

        @staticmethod
        def time():
            return epoch

    monkeypatch.setattr(store, "time", _FrozenTime)
    path = store.append_snapshot(_rows(), run_id="r1", root=tmp_path)
    assert path.name == "2026-10.jsonl"

    rec = json.loads(path.read_text().splitlines()[0])
    assert _time.strftime("%Y-%m", _time.gmtime(rec["ts"])) == path.stem

def test_record_carries_bid_ask():
    rows = rank(enumerate_pairs([_q("lighter", 0.12, bid=77290.0, ask=77310.0),
                                 _q("risex", 0.0)]), now_ms=NOW_MS)
    rec = row_to_record(rows[0], run_id="r1")
    assert (rec["short_bid"], rec["short_ask"]) == (77290.0, 77310.0)
    assert (rec["long_bid"], rec["long_ask"]) == (None, None)
    json.dumps(rec, allow_nan=False)

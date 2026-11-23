from __future__ import annotations

import json
import pathlib
import time
import os
import tempfile

from funding_arb.rank import RankedRow


def write_run_status(root: pathlib.Path, status: dict) -> None:
    """Atomically expose failures/empty runs even when there are no row snapshots."""
    directory = pathlib.Path(root) / "snapshots"
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as fh:
        json.dump(status, fh, allow_nan=False)
        name = fh.name
    os.replace(name, directory / "latest-run.json")


def row_to_record(r: RankedRow, run_id: str) -> dict:
    s, l = r.row.short_quote, r.row.long_quote
    return {
        "schema_version": 2,
        "signal_type": "indicative_funding_screen",
        "execution_verified": False,
        "run_id": run_id,
        "ts": time.time(),
        "base": r.row.base,
        "short_venue": s.venue,
        "long_venue": l.venue,
        "short_symbol": s.venue_symbol,
        "long_symbol": l.venue_symbol,
        "short_multiplier": s.multiplier,
        "long_multiplier": l.multiplier,
        "asset_class": s.asset_class,
        "short_apr": s.apr,
        "long_apr": l.apr,
        # raw values retained so any row can be reconstructed and audited
        "short_native_rate": s.native_rate,
        "long_native_rate": l.native_rate,
        "short_native_interval_s": s.native_interval_s,
        "long_native_interval_s": l.native_interval_s,
        "short_rate_basis_s": s.rate_basis_s,
        "long_rate_basis_s": l.rate_basis_s,
        "short_fetched_at": s.fetched_at,
        "long_fetched_at": l.fetched_at,
        "hold_days": r.hold_days,
        "estimated_hold_return": r.net_apr * r.hold_days / 365,
        "short_mark": s.mark_price,
        "long_mark": l.mark_price,
        "short_bid": s.bid,
        "short_ask": s.ask,
        "long_bid": l.bid,
        "long_ask": l.ask,
        "min_oi_usd": min(s.open_interest_usd or 0.0, l.open_interest_usd or 0.0),
        "gross_apr": r.row.gross_apr,
        "rt_cost": r.rt_cost,
        "net_apr": r.net_apr,
        "breakeven_days": (None if r.breakeven_days == float("inf") else r.breakeven_days),
        "min_hold_days": r.min_hold_days,
        "tags": list(r.tags),
        "passes": r.passes,
        "reject_reason": r.reject_reason,
    }


def append_snapshot(rows: list[RankedRow], run_id: str, root: pathlib.Path) -> pathlib.Path:
    """Append one line per row to snapshots/YYYY-MM.jsonl. Write-only."""
    directory = pathlib.Path(root) / "snapshots"
    directory.mkdir(parents=True, exist_ok=True)
    # UTC, because row_to_record stamps ts as a UTC epoch. Local time would file
    # rows into the wrong month's bucket for up to a day either side of a boundary.
    path = directory / f"{time.strftime('%Y-%m', time.gmtime())}.jsonl"
    with path.open("a", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(row_to_record(r, run_id), allow_nan=False) + "\n")
    return path

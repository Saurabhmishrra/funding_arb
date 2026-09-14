from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time
import uuid

from funding_arb.calibrate import CalibrationError, calibrate
from funding_arb.normalize import apply_class_map, build_class_map
from funding_arb.pairs import enumerate_pairs
from funding_arb.rank import DEFAULT_HOLD_DAYS, MAX_AGE_S, MIN_OI_USD, drop_stale, rank
from funding_arb.store import append_snapshot, row_to_record
from funding_arb.venues.base import FundingQuote
from funding_arb.venues.hyperliquid import HyperliquidAdapter
from funding_arb.venues.lighter import LighterAdapter
from funding_arb.venues.risex import RisexAdapter
from funding_arb.venues.variational import VariationalAdapter


def ADAPTERS():
    return [HyperliquidAdapter(), LighterAdapter(), VariationalAdapter(), RisexAdapter()]


def collect(adapters, *, strict: bool = True):
    """Fetch every venue. One failure degrades to the rest and is reported by name."""
    quotes: list[FundingQuote] = []
    references: dict[str, dict[str, float]] = {}
    failed: list[str] = []
    for adapter in adapters:
        try:
            quotes.extend(adapter.fetch())
            if hasattr(adapter, "fetch_references"):
                references = adapter.fetch_references()
        except Exception as exc:  # noqa: BLE001 - one venue must not sink the run
            failed.append(adapter.name)
            if strict:
                print(f"warning: {adapter.name} failed: {exc}", file=sys.stderr)
    return quotes, references, failed


def _fmt_table(ranked, limit: int) -> str:
    head = (f"{'SYM':<10}{'SHORT':<13}{'LONG':<13}{'GROSS%':>8}{'RT%':>7}"
            f"{'BE_D':>7}{'HOLD_D':>7}{'NET%':>8}  TAGS")
    lines = [head, "-" * len(head)]
    shown = [r for r in ranked if r.passes][:limit]
    for r in shown:
        lines.append(
            f"{r.row.base:<10}{r.row.short_venue:<13}{r.row.long_venue:<13}"
            f"{r.row.gross_apr*100:>8.1f}{r.rt_cost*100:>7.3f}"
            f"{r.breakeven_days:>7.2f}{r.min_hold_days:>7.2f}{r.net_apr*100:>8.1f}"
            f"  {','.join(r.tags)}"
        )
    if not shown:
        lines.append("(no rows passed the gates)")
    lines.append("")
    lines.append("net APR is per unit of ONE leg's notional; unlevered capital is ~2x that.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="funding-arb")
    p.add_argument("--hold-days", type=float, default=DEFAULT_HOLD_DAYS)
    p.add_argument("--min-oi", type=float, default=MIN_OI_USD)
    p.add_argument("--max-age", type=float, default=MAX_AGE_S,
                   help="exclude a venue whose payload is older than this many seconds")
    p.add_argument("--include-rwa", action="store_true")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--json", action="store_true")
    p.add_argument("--no-snapshot", action="store_true")
    p.add_argument("--snapshot-root", default=".")
    args = p.parse_args(argv)

    quotes, references, failed = collect(ADAPTERS(), strict=not args.json)

    quotes, stale = drop_stale(quotes, now=time.time(), max_age_s=args.max_age)
    if stale:
        # named, not silently omitted
        print(f"stale (>{args.max_age:g}s), excluded: {', '.join(stale)}", file=sys.stderr)
        failed.extend(stale)

    if not quotes:
        print("error: no venue returned usable data", file=sys.stderr)
        return 2

    quotes = apply_class_map(quotes, build_class_map(quotes))

    try:
        report = calibrate(quotes, references)
    except CalibrationError as exc:
        print(str(exc), file=sys.stderr)
        return 3

    ranked = rank(
        enumerate_pairs(quotes),
        hold_days=args.hold_days,
        min_oi_usd=args.min_oi,
        now_ms=int(time.time() * 1000),
        include_rwa=args.include_rwa,
    )

    run_id = uuid.uuid4().hex[:12]
    if not args.no_snapshot:
        append_snapshot(ranked, run_id=run_id, root=pathlib.Path(args.snapshot_root))

    if args.json:
        print(json.dumps({
            "run_id": run_id,
            "failed_venues": failed,
            "calibration": {
                "ok": report.ok,
                "hl_cross_ratio": report.hl_cross_ratio,
                "binance_anchor": report.binance_anchor,
                "ratios": report.ratios,
            },
            "rows": [row_to_record(r, run_id) for r in ranked],
        }, indent=2))
    else:
        if failed:
            print(f"degraded: {', '.join(failed)} unavailable\n", file=sys.stderr)
        print(_fmt_table(ranked, args.limit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

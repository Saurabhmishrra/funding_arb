from __future__ import annotations

import argparse
import json
import math
import pathlib
import sys
import time
import uuid

from funding_arb.calibrate import CalibrationError, calibrate
from funding_arb.normalize import apply_class_map, build_class_map
from funding_arb.pairs import enumerate_pairs
from funding_arb.rank import DEFAULT_HOLD_DAYS, MAX_AGE_S, MIN_OI_USD, drop_stale, rank
from funding_arb.store import append_snapshot, row_to_record, write_run_status
from funding_arb.venues.base import FundingQuote
from funding_arb.venues.hyperliquid import HyperliquidAdapter
from funding_arb.venues.lighter import LighterAdapter
from funding_arb.venues.risex import RisexAdapter
from funding_arb.venues.variational import VariationalAdapter


def ADAPTERS():
    return [HyperliquidAdapter(), LighterAdapter(), VariationalAdapter(), RisexAdapter()]


def collect(adapters, *, strict: bool = True):
    """Fetch every venue. One failure degrades to the rest and is reported by name.

    Quotes and reference rates are fetched independently. They are different
    endpoints answering different questions, so a venue whose quotes arrived is NOT
    a failed venue just because its reference feed did not — reporting it as failed
    while its quotes build hundreds of rows is a lie about what the run contains.
    Returns (quotes, references, failed, reference_failed).
    """
    quotes: list[FundingQuote] = []
    references: dict[str, dict[str, float]] = {}
    failed: list[str] = []
    ref_failed: list[str] = []
    for adapter in adapters:
        try:
            fetched = adapter.fetch()
            if not fetched:
                raise ValueError("no usable markets returned")
            quotes.extend(fetched)
        except Exception as exc:  # noqa: BLE001 - one venue must not sink the run
            failed.append(adapter.name)
            if strict:
                print(f"warning: {adapter.name} failed: {exc}", file=sys.stderr)
        if not hasattr(adapter, "fetch_references"):
            continue
        try:
            for exchange, rates in adapter.fetch_references().items():
                # merge, never assign: a second reference-producing adapter must not
                # erase the first one's rates
                references.setdefault(exchange, {}).update(rates)
        except Exception as exc:  # noqa: BLE001
            ref_failed.append(adapter.name)
            if strict:
                print(f"warning: {adapter.name} reference rates failed: {exc}",
                      file=sys.stderr)
    return quotes, references, failed, ref_failed


def _json_num(x):
    """NaN and +-inf are not JSON. json.dumps emits them as bare NaN/Infinity, which
    strict parsers (Go, serde, JSON.parse) reject outright — and this JSON is the
    seam a later executor reads. None is the honest encoding of "not available".
    """
    return x if isinstance(x, float) and math.isfinite(x) else (
        x if isinstance(x, int) else None)


def _fmt_calibration(report) -> str:
    """Calibration status for humans. A skipped check is NOT a passed check, so the
    header says so: report.ok is only "no failures", and a run where both primary
    guards never executed must not read like one where they passed.
    """
    head = "calibration: ok" if report.ok else "calibration: FAILED"
    head += " (conversion consistency; native API units still require independent verification)"
    if report.skipped:
        head += f"  [{len(report.skipped)} check(s) SKIPPED — not verified]"
    lines = [head, report.render()]
    for failure in report.failures:
        lines.append(f"  failure: {failure}")
    return "\n".join(lines)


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

    # argparse type=float accepts 0 and negatives, and both corrupt the ranking
    # silently rather than loudly: hold_days divides the cost term, so 0 raises
    # ZeroDivisionError deep inside rank() and a negative value flips the
    # round-trip cost into a CREDIT — a 50% gross spread reports 53.1% net and
    # passes every gate. A negative OI floor disables the liquidity gate outright.
    if not math.isfinite(args.hold_days) or args.hold_days <= 0:
        print(f"error: --hold-days must be greater than 0, got {args.hold_days:g} "
              f"(0 divides by zero in the net-APR term; a negative value turns the "
              f"round-trip cost into a credit)", file=sys.stderr)
        return 2
    if not math.isfinite(args.min_oi) or args.min_oi < 0:
        print(f"error: --min-oi must not be negative, got {args.min_oi:g} "
              f"(a negative floor disables the liquidity gate entirely)",
              file=sys.stderr)
        return 2

    if not math.isfinite(args.max_age) or args.max_age <= 0:
        print("error: --max-age must be finite and greater than 0", file=sys.stderr)
        return 2
    if args.limit < 1:
        print("error: --limit must be greater than 0", file=sys.stderr)
        return 2

    quotes, references, failed, ref_failed = collect(ADAPTERS(), strict=not args.json)
    run_id = uuid.uuid4().hex[:12]

    def save_status(state, **extra):
        if not args.no_snapshot:
            write_run_status(pathlib.Path(args.snapshot_root), {
                "run_id": run_id, "ts": time.time(), "state": state,
                "failed_venues": failed, "reference_failed_venues": ref_failed,
                "hold_days": args.hold_days, "min_oi_usd": args.min_oi,
                "schema_version": 2, **extra,
            })

    quotes, stale = drop_stale(quotes, now=time.time(), max_age_s=args.max_age)
    if stale:
        # named, not silently omitted
        print(f"stale (>{args.max_age:g}s), excluded: {', '.join(stale)}", file=sys.stderr)
        failed.extend(stale)

    if not quotes:
        save_status("failed", reason="no venue returned usable data")
        print("error: no venue returned usable data", file=sys.stderr)
        return 2

    quotes = apply_class_map(quotes, build_class_map(quotes))

    try:
        report = calibrate(quotes, references)
    except CalibrationError as exc:
        save_status("failed", reason=str(exc))
        print(str(exc), file=sys.stderr)
        return 3

    ranked = rank(
        enumerate_pairs(quotes),
        hold_days=args.hold_days,
        min_oi_usd=args.min_oi,
        now_ms=int(time.time() * 1000),
        include_rwa=args.include_rwa,
    )

    if not args.no_snapshot:
        append_snapshot(ranked, run_id=run_id, root=pathlib.Path(args.snapshot_root))
    save_status("degraded" if failed or ref_failed else "ok", rows=len(ranked),
                calibration_warnings=list(report.warnings),
                calibration_skipped=list(report.skipped))

    if args.json:
        print(json.dumps({
            "schema_version": 2,
            "run_id": run_id,
            "hold_days": args.hold_days,
            "min_oi_usd": args.min_oi,
            "max_age_s": args.max_age,
            "signal_type": "indicative_funding_screen",
            "execution_verified": False,
            "failed_venues": failed,
            "reference_failed_venues": ref_failed,
            "calibration": {
                "ok": report.ok,
                "hl_cross_ratio": _json_num(report.hl_cross_ratio),
                "binance_anchor": _json_num(report.binance_anchor),
                "ratios": {k: _json_num(v) for k, v in report.ratios.items()},
                "skipped": list(report.skipped),
                "failures": list(report.failures),
                "warnings": list(report.warnings),
            },
            "rows": [row_to_record(r, run_id) for r in ranked],
        }, indent=2, allow_nan=False))
    else:
        print("INDICATIVE screen: execution, depth, basis risk and realized funding are unverified.")
        if failed:
            print(f"degraded: {', '.join(failed)} unavailable\n", file=sys.stderr)
        if ref_failed:
            print(f"reference rates unavailable from: {', '.join(ref_failed)} "
                  f"— calibration checks below may be skipped\n", file=sys.stderr)
        print(_fmt_calibration(report))
        print()
        print(_fmt_table(ranked, args.limit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

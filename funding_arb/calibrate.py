from __future__ import annotations

import statistics
import math
from dataclasses import dataclass, field

from funding_arb.venues.base import FundingQuote
from funding_arb.venues.lighter import EIGHT_HOUR_TO_APR

# One quantity from two independent sources — tight band.
HL_CROSS_BAND = (0.75, 1.33)
# Venues genuinely disagree; this only catches order-of-magnitude unit drift.
VENUE_BAND = (0.25, 4.0)
BINANCE_ANCHOR_BAND = (5e-5, 2e-4)
# Ratios against a near-zero reference explode, so ignore those symbols.
MIN_REF_APR = 0.02
# A median over a handful of symbols is noise. RISEx overlaps Hyperliquid on only
# ~14 usable symbols, so below this the check is skipped rather than risked.
MIN_SAMPLES = 5


class CalibrationError(Exception):
    pass


@dataclass(frozen=True)
class CalibrationReport:
    ratios: dict[str, float] = field(default_factory=dict)
    hl_cross_ratio: float = float("nan")
    binance_anchor: float = float("nan")
    ok: bool = True
    failures: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def render(self) -> str:
        lines = [
            f"  HL own vs Lighter's HL mirror : {self.hl_cross_ratio:.4f}  "
            f"(band {HL_CROSS_BAND[0]}-{HL_CROSS_BAND[1]})",
            f"  Binance BTC 8h anchor         : {self.binance_anchor:.3e}  "
            f"(band {BINANCE_ANCHOR_BAND[0]:.0e}-{BINANCE_ANCHOR_BAND[1]:.0e})",
        ]
        for venue, ratio in sorted(self.ratios.items()):
            flag = "" if VENUE_BAND[0] <= ratio <= VENUE_BAND[1] else "   <-- OUT OF BAND"
            lines.append(f"  {venue:<14s} median ratio vs HL : {ratio:10.4f}{flag}")
        for note in self.skipped:
            lines.append(f"  skipped: {note}")
        for note in self.warnings:
            lines.append(f"  warning: {note}")
        return "\n".join(lines)


def _median_ratio(
    quotes: list[FundingQuote], reference: dict[str, float]
) -> tuple[float | None, int]:
    ratios = []
    for q in quotes:
        ref = reference.get(q.base)
        if ref is None or abs(ref) < MIN_REF_APR:
            continue
        ratios.append(abs(q.apr) / abs(ref))
    if not ratios:
        return None, 0
    return statistics.median(ratios), len(ratios)


def calibrate(
    quotes: list[FundingQuote],
    references: dict[str, dict[str, float]],
    *,
    strict: bool = True,
) -> CalibrationReport:
    """Check conversion invariants; compare markets as diagnostics only.

    A different venue's economic rate cannot verify units. Rates can legitimately
    diverge or change sign; a Binance BTC rate is not a fixed physical constant.
    The conversion check detects implementation drift, not an undocumented API
    changing the meaning of its native field.
    """
    failures: list[str] = []
    skipped: list[str] = []
    warnings: list[str] = []

    for q in quotes:
        if q.rate_basis_s is None:
            continue
        expected = q.native_rate * (365 * 86400 / q.rate_basis_s)
        if not math.isclose(q.apr, expected, rel_tol=1e-9, abs_tol=1e-12):
            failures.append(f"{q.venue} {q.venue_symbol}: APR/native rate conversion mismatch")
    unverified = sorted({q.venue for q in quotes if q.rate_basis_s is None})
    for venue in unverified:
        skipped.append(f"{venue} conversion invariant (rate basis absent)")

    by_venue: dict[str, list[FundingQuote]] = {}
    for q in quotes:
        by_venue.setdefault(q.venue, []).append(q)

    hl_ref = {q.base: q.apr for q in by_venue.get("hyperliquid", [])}
    mirror = references.get("hyperliquid", {})

    # Check 1 — HL against Lighter's mirror of HL. Skipped if Lighter is unavailable:
    # a missing reference is degradation, not unit drift.
    cross_ratios = [
        abs(mirror[b]) / abs(a)
        for b, a in hl_ref.items()
        if b in mirror and abs(a) >= MIN_REF_APR
    ]
    if cross_ratios:
        hl_cross = statistics.median(cross_ratios)
        if not (HL_CROSS_BAND[0] <= hl_cross <= HL_CROSS_BAND[1]):
            warnings.append(
                f"hyperliquid/lighter-mirror cross-check ratio {hl_cross:.4f} "
                f"outside {HL_CROSS_BAND}"
            )
    else:
        hl_cross = float("nan")
        skipped.append("hyperliquid/lighter-mirror cross-check (no reference rates)")

    # Check 2 — Binance BTC absolute anchor, backed out of the APR conversion.
    binance_btc = references.get("binance", {}).get("BTC")
    if binance_btc is None:
        anchor = float("nan")
        skipped.append("binance BTC anchor (no reference rates)")
    else:
        # the reference arrives already annualized by the same constant, so back it
        # out with that constant rather than a second hardcoded copy of it
        anchor = binance_btc / EIGHT_HOUR_TO_APR
        if not (BINANCE_ANCHOR_BAND[0] <= anchor <= BINANCE_ANCHOR_BAND[1]):
            warnings.append(
                f"binance BTC 8h anchor {anchor:.3e} outside {BINANCE_ANCHOR_BAND}"
            )

    # Check 3 — each venue against the HL reference.
    ratios: dict[str, float] = {}
    for venue, vq in by_venue.items():
        if venue == "hyperliquid":
            continue
        ratio, n = _median_ratio(vq, hl_ref)
        if ratio is None:
            skipped.append(f"{venue} vs hyperliquid (no overlapping symbols)")
            continue
        ratios[venue] = ratio
        if n < MIN_SAMPLES:
            skipped.append(f"{venue} vs hyperliquid (only {n} samples, need {MIN_SAMPLES})")
            continue
        if not (VENUE_BAND[0] <= ratio <= VENUE_BAND[1]):
            warnings.append(
                f"{venue} median ratio {ratio:.4f} vs hyperliquid outside {VENUE_BAND} "
                f"— investigate timing, market divergence and API units"
            )

    report = CalibrationReport(
        ratios=ratios,
        hl_cross_ratio=hl_cross,
        binance_anchor=anchor,
        ok=not failures,
        failures=tuple(failures),
        skipped=tuple(skipped),
        warnings=tuple(warnings),
    )
    if failures and strict:
        raise CalibrationError(
            "calibration failed, refusing to emit signals:\n"
            + "\n".join(f"  - {f}" for f in failures)
            + "\n\n"
            + report.render()
        )
    return report

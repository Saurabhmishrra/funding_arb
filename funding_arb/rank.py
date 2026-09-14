from __future__ import annotations

from dataclasses import dataclass
import math

from funding_arb.costs import round_trip_cost
from funding_arb.pairs import SpreadRow
from funding_arb.venues.base import FundingQuote

DEFAULT_HOLD_DAYS = 7.0
MIN_OI_USD = 250_000.0
SUSPECT_APR = 5.0          # 500% APR — a stale quote until proven otherwise
MAX_AGE_S = 120.0          # a venue payload older than this is excluded outright
MS_PER_DAY = 86_400_000.0


def drop_stale(
    quotes: list[FundingQuote],
    *,
    now: float,
    max_age_s: float = MAX_AGE_S,
) -> tuple[list[FundingQuote], list[str]]:
    """Exclude whole venues whose payload is stale. Returns (kept, dropped venue names).

    Staleness is a property of a fetch, not of a symbol, so if any quote from a venue
    is stale the whole venue goes — a half-stale venue would pair fresh prices against
    old ones.
    """
    if not math.isfinite(max_age_s) or max_age_s <= 0:
        raise ValueError("max_age_s must be finite and positive")
    stale_venues = {q.venue for q in quotes
                    if (now - q.fetched_at) > max_age_s or q.fetched_at > now + 5}
    kept = [q for q in quotes if q.venue not in stale_venues]
    return kept, sorted(stale_venues)


@dataclass(frozen=True)
class RankedRow:
    row: SpreadRow
    rt_cost: float
    net_apr: float
    breakeven_days: float
    min_hold_days: float
    tags: tuple[str, ...]
    passes: bool
    reject_reason: str | None
    hold_days: float = DEFAULT_HOLD_DAYS


def _days_to_settle(q: FundingQuote, now_ms: int) -> float:
    """Time until this leg next pays. Falls back to the interval when unknown."""
    if q.next_funding_time_ms:
        delta = (q.next_funding_time_ms - now_ms) / MS_PER_DAY
        if delta > 0:
            return delta
    return q.native_interval_s / 86_400.0


def rank(
    rows: list[SpreadRow],
    *,
    hold_days: float = DEFAULT_HOLD_DAYS,
    min_oi_usd: float = MIN_OI_USD,
    now_ms: int,
    include_rwa: bool = False,
) -> list[RankedRow]:
    if not math.isfinite(hold_days) or hold_days <= 0:
        raise ValueError("hold_days must be finite and positive")
    if not math.isfinite(min_oi_usd) or min_oi_usd < 0:
        raise ValueError("min_oi_usd must be finite and nonnegative")
    out: list[RankedRow] = []
    for row in rows:
        rt = round_trip_cost(row.short_quote, row.long_quote)
        gross = row.gross_apr
        net = gross - 365.0 * rt / hold_days
        breakeven = (365.0 * rt / gross) if gross > 0 else float("inf")
        min_hold = max(
            _days_to_settle(row.short_quote, now_ms),
            _days_to_settle(row.long_quote, now_ms),
        )

        tags: list[str] = []
        if row.mirrored:
            tags.append("MIRRORED")
        if row.short_quote.apr == 0.0 or row.long_quote.apr == 0.0:
            tags.append("ZERO_LEG")
        if gross > SUSPECT_APR:
            tags.append("SUSPECT")
        if breakeven < min_hold:
            tags.append("TIMING")
        oi = min(row.short_quote.open_interest_usd or 0.0,
                 row.long_quote.open_interest_usd or 0.0)
        if oi < min_oi_usd:
            tags.append("THIN")

        classes = {row.short_quote.asset_class, row.long_quote.asset_class}
        reject: str | None = None
        if "MIRRORED" in tags:
            reject = "MIRRORED: observed funding rates are approximately equal"
        elif "SUSPECT" in tags:
            reject = "SUSPECT: extreme spread requires independent verification"
        elif "THIN" in tags:
            reject = f"THIN: min leg OI ${oi:,.0f} below ${min_oi_usd:,.0f}"
        elif not include_rwa and classes != {"crypto"}:
            reject = f"asset_class {sorted(classes)} excluded (use --include-rwa)"
        elif hold_days < min_hold:
            reject = "TIMING: requested hold ends before both legs can settle"
        elif net <= 0:
            reject = f"net APR {net:.4f} not positive at {hold_days:g}d hold"

        out.append(
            RankedRow(
                row=row,
                rt_cost=rt,
                net_apr=net,
                breakeven_days=breakeven,
                min_hold_days=min_hold,
                tags=tuple(tags),
                passes=reject is None,
                reject_reason=reject,
                hold_days=hold_days,
            )
        )
    out.sort(key=lambda r: r.net_apr, reverse=True)
    return out

from __future__ import annotations

import itertools
from dataclasses import dataclass

from funding_arb.venues.base import FundingQuote

MIRROR_EPS = 1e-6


@dataclass(frozen=True)
class SpreadRow:
    base: str
    short_quote: FundingQuote  # higher APR — short this leg
    long_quote: FundingQuote   # lower APR — long this leg
    gross_apr: float
    mirrored: bool

    @property
    def short_venue(self) -> str:
        return self.short_quote.venue

    @property
    def long_venue(self) -> str:
        return self.long_quote.venue


def enumerate_pairs(quotes: list[FundingQuote]) -> list[SpreadRow]:
    """Every venue pair for every base present on at least two venues."""
    by_base: dict[str, list[FundingQuote]] = {}
    for q in quotes:
        by_base.setdefault(q.base, []).append(q)

    rows: list[SpreadRow] = []
    for base, qs in by_base.items():
        if len(qs) < 2:
            continue
        for a, b in itertools.combinations(sorted(qs, key=lambda x: x.venue), 2):
            if a.venue == b.venue:
                # combinations() assumes one quote per venue, and that is not
                # guaranteed: RISEx ships "DOGE/USDC [deprecated-...]" alongside the
                # live DOGE/USDC and canon_symbol reduces both to DOGE. Only the
                # active flag keeps them apart today. Two listings on one venue are
                # not a cross-venue arb — there is nothing to carry between them.
                continue
            # Positive funding means longs pay shorts, so short the higher rate.
            short_q, long_q = (a, b) if a.apr >= b.apr else (b, a)
            gross = short_q.apr - long_q.apr
            rows.append(
                SpreadRow(
                    base=base,
                    short_quote=short_q,
                    long_quote=long_q,
                    gross_apr=gross,
                    mirrored=gross < MIRROR_EPS,
                )
            )
    return rows

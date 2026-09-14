from __future__ import annotations
import pytest
from funding_arb.cli import collect, ADAPTERS
from funding_arb.calibrate import calibrate

pytestmark = pytest.mark.live

def test_live_all_venues_fetch_and_calibrate():
    quotes, refs, failed, ref_failed = collect(ADAPTERS(), strict=False)
    assert not failed, f"venues failed: {failed}"
    assert not ref_failed, f"reference feeds failed: {ref_failed}"
    venues = {q.venue for q in quotes}
    assert venues == {"hyperliquid", "lighter", "variational", "risex"}
    assert len(quotes) > 400
    report = calibrate(quotes, refs)
    assert report.ok, report.render()

def test_live_venue_fields_we_depend_on_are_still_present():
    """Canary for the two venue-declared fields the cost and class models now read.

    If RISEx stops sending `category` or Lighter stops sending `taker_fee`, both
    degrade to a fail-closed default and nothing crashes — which is precisely why
    this needs a live assertion to notice.
    """
    quotes, _, failed, _ = collect(ADAPTERS(), strict=False)
    assert not failed

    risex = [q for q in quotes if q.venue == "risex"]
    assert risex, "no risex quotes"
    assert all(q.asset_class in ("crypto", "rwa") for q in risex), \
        "RISEx category is no longer classifying every active market"
    assert {q.asset_class for q in risex} == {"crypto", "rwa"}, \
        "RISEx should still list both crypto and RWA markets"

    lighter = [q for q in quotes if q.venue == "lighter"]
    assert lighter, "no lighter quotes"
    assert all(q.taker_fee is not None for q in lighter), \
        "Lighter's live taker fee is no longer being read — legs would price off a constant"

def test_live_no_rwa_instrument_passes_the_default_gates():
    """The failure this branch exists to stop: RWA ranking as tradeable crypto."""
    from funding_arb.normalize import apply_class_map, build_class_map
    from funding_arb.pairs import enumerate_pairs
    from funding_arb.rank import rank
    import time

    quotes, _, failed, _ = collect(ADAPTERS(), strict=False)
    assert not failed
    quotes = apply_class_map(quotes, build_class_map(quotes))
    passing = [r for r in rank(enumerate_pairs(quotes),
                               now_ms=int(time.time() * 1000)) if r.passes]

    known_rwa = {"QQQ", "SOXL", "BZ", "IWM", "US500", "XLE", "XBI", "UVXY", "TMF",
                 "TZA", "SOXS", "URNM", "KSTR", "DRAM", "SPCX", "EWJ", "EWY", "EWZ",
                 "EWT", "CL", "XAU", "XAG", "XPT", "XPD", "COPPER", "SPY", "KORU",
                 "MSTR", "TSLA", "INTC", "MU", "CRCL", "SNDK", "NFLX", "NATGAS"}
    leaked = sorted({r.row.base for r in passing if r.row.base in known_rwa})
    assert leaked == [], f"RWA instruments ranked as tradeable: {leaked}"
    assert all(r.row.short_quote.asset_class == "crypto"
               and r.row.long_quote.asset_class == "crypto" for r in passing)

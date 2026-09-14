from __future__ import annotations
import pytest
from funding_arb.cli import collect, ADAPTERS
from funding_arb.calibrate import calibrate

pytestmark = pytest.mark.live

def test_live_all_venues_fetch_and_calibrate():
    quotes, refs, failed = collect(ADAPTERS(), strict=False)
    assert not failed, f"venues failed: {failed}"
    venues = {q.venue for q in quotes}
    assert venues == {"hyperliquid", "lighter", "variational", "risex"}
    assert len(quotes) > 400
    report = calibrate(quotes, refs)
    assert report.ok, report.render()

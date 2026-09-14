from __future__ import annotations
import dataclasses, pytest
from funding_arb.calibrate import calibrate, CalibrationError
from funding_arb.venues.hyperliquid import HyperliquidAdapter
from funding_arb.venues.lighter import LighterAdapter
from funding_arb.venues.variational import VariationalAdapter
from funding_arb.venues.risex import RisexAdapter

@pytest.fixture
def all_quotes(hl_raw, lighter_funding_raw, lighter_books_raw, variational_raw, risex_raw):
    return (HyperliquidAdapter().parse(hl_raw, 0.0)
            + LighterAdapter().parse(lighter_funding_raw, lighter_books_raw, 0.0)
            + VariationalAdapter().parse(variational_raw, 0.0)
            + RisexAdapter().parse(risex_raw, 0.0))

@pytest.fixture
def refs(lighter_funding_raw):
    return LighterAdapter().reference_rates(lighter_funding_raw)

def test_real_fixtures_pass_calibration(all_quotes, refs):
    rep = calibrate(all_quotes, refs)
    assert rep.ok, rep.failures
    # measured against the committed fixtures: exactly 1.0000
    assert 0.75 <= rep.hl_cross_ratio <= 1.33
    assert 5e-5 <= rep.binance_anchor <= 2e-4
    # measured: lighter 0.96, variational 1.00, risex 1.34
    for venue, ratio in rep.ratios.items():
        assert 0.25 <= ratio <= 4.0, (venue, ratio)

def test_thin_sample_venue_is_skipped_not_failed():
    """A median over a couple of symbols is noise, not evidence of drift."""
    from funding_arb.venues.base import FundingQuote
    def q(venue, base, apr):
        return FundingQuote(venue=venue, base=base, venue_symbol=base, multiplier=1,
                            asset_class="crypto", apr=apr, native_rate=apr,
                            native_interval_s=3600, mark_price=1.0,
                            open_interest_usd=1e9, next_funding_time_ms=None,
                            quoted_spread_bps=None, fetched_at=0.0)
    quotes = [q("hyperliquid", "A", 0.10), q("risex", "A", 9.0)]  # wildly off, n=1
    rep = calibrate(quotes, {}, strict=True)
    assert rep.ok
    assert any("only 1 samples" in s for s in rep.skipped)

def test_variational_scaled_by_interval_is_rejected(all_quotes, refs):
    """The exact bug the guard exists to catch: treating funding_rate as per-8h."""
    broken = [dataclasses.replace(q, apr=q.apr * 1095) if q.venue == "variational" else q
              for q in all_quotes]
    with pytest.raises(CalibrationError, match="variational"):
        calibrate(broken, refs)

def test_variational_read_as_percent_is_rejected(all_quotes, refs):
    broken = [dataclasses.replace(q, apr=q.apr * 10.95) if q.venue == "variational" else q
              for q in all_quotes]
    with pytest.raises(CalibrationError):
        calibrate(broken, refs)

def test_strict_false_reports_without_raising(all_quotes, refs):
    broken = [dataclasses.replace(q, apr=q.apr * 1095) if q.venue == "variational" else q
              for q in all_quotes]
    rep = calibrate(broken, refs, strict=False)
    assert rep.ok is False
    assert any("variational" in f for f in rep.failures)

def test_lighter_wrong_constant_is_rejected(all_quotes, refs):
    broken = [dataclasses.replace(q, apr=q.apr * 8.0) if q.venue == "lighter" else q
              for q in all_quotes]
    with pytest.raises(CalibrationError, match="lighter"):
        calibrate(broken, refs)

def test_missing_references_skip_rather_than_fail(all_quotes):
    """Lighter being down must not abort the run - that is degradation, not drift."""
    rep = calibrate(all_quotes, {})
    assert rep.ok, rep.failures
    assert any("mirror" in s for s in rep.skipped)
    assert any("binance" in s for s in rep.skipped)
    assert "variational" in rep.ratios   # check 3 still ran

def test_unit_drift_still_caught_without_references(all_quotes):
    broken = [dataclasses.replace(q, apr=q.apr * 1095) if q.venue == "variational" else q
              for q in all_quotes]
    with pytest.raises(CalibrationError, match="variational"):
        calibrate(broken, {})

def test_binance_anchor_backs_out_lighters_own_unit_constant():
    """The reference arrives already annualized by Lighter's 8h constant, so the
    anchor must divide by that same constant, not by a second hardcoded copy that
    could drift away from it."""
    import pytest
    from funding_arb import calibrate as cal
    from funding_arb.venues.lighter import EIGHT_HOUR_TO_APR

    assert cal.EIGHT_HOUR_TO_APR == EIGHT_HOUR_TO_APR == 1095
    eight_hour_rate = 9.134e-05                      # Binance's classic 0.01%/8h floor
    refs = {"binance": {"BTC": eight_hour_rate * EIGHT_HOUR_TO_APR}}
    report = cal.calibrate([], refs, strict=False)
    assert report.binance_anchor == pytest.approx(eight_hour_rate)
    assert report.ok

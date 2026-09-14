from __future__ import annotations
import json, pytest
from funding_arb.cli import collect, main

class _Good:
    name = "good"
    def __init__(self, quotes): self._q = quotes
    def fetch(self): return self._q

class _Bad:
    name = "bad"
    def fetch(self): raise RuntimeError("venue down")

class _RefOnlyBroken:
    """Quotes arrive fine; only the reference feed is down."""
    name = "reffy"
    def __init__(self, quotes): self._q = quotes
    def fetch(self): return self._q
    def fetch_references(self): raise RuntimeError("reference endpoint down")

class _Refs:
    def __init__(self, name, refs): self.name, self._r = name, refs
    def fetch(self): return []
    def fetch_references(self): return self._r

def _quotes(hl_raw):
    from funding_arb.venues.hyperliquid import HyperliquidAdapter
    return HyperliquidAdapter().parse(hl_raw, now=0.0)

def test_failed_venue_degrades_rather_than_crashing(hl_raw):
    quotes, refs, failed, ref_failed = collect([_Good(_quotes(hl_raw)), _Bad()], strict=False)
    assert failed == ["bad"]
    assert len(quotes) > 0

def test_all_venues_failing_yields_empty_not_exception():
    quotes, refs, failed, ref_failed = collect([_Bad()], strict=False)
    assert quotes == []
    assert failed == ["bad"]

def test_stale_venue_is_reported_in_failed(tmp_path, monkeypatch, capsys, hl_raw):
    """A venue whose payload is old is excluded and named, not silently dropped."""
    from funding_arb.venues import hyperliquid, lighter, variational, risex
    old = _quotes(hl_raw)   # parsed with now=0.0, therefore ancient
    monkeypatch.setattr(hyperliquid.HyperliquidAdapter, "fetch", lambda self: old)
    for mod, cls in ((lighter, "LighterAdapter"), (variational, "VariationalAdapter"),
                     (risex, "RisexAdapter")):
        monkeypatch.setattr(getattr(mod, cls), "fetch", lambda self: [])
    monkeypatch.setattr(lighter.LighterAdapter, "fetch_references", lambda self: {})
    rc = main(["--json", "--snapshot-root", str(tmp_path)])
    assert rc == 2
    assert "stale" in capsys.readouterr().err

def test_main_json_output_is_parseable(tmp_path, monkeypatch, capsys,
                                       hl_raw, lighter_funding_raw, lighter_books_raw,
                                       variational_raw, risex_raw):
    from funding_arb.venues import hyperliquid, lighter, variational, risex
    monkeypatch.setattr(hyperliquid.HyperliquidAdapter, "fetch",
                        lambda self: self.parse(hl_raw, now=0.0))
    monkeypatch.setattr(lighter.LighterAdapter, "fetch",
                        lambda self: self.parse(lighter_funding_raw, lighter_books_raw, now=0.0))
    monkeypatch.setattr(lighter.LighterAdapter, "fetch_references",
                        lambda self: self.reference_rates(lighter_funding_raw))
    monkeypatch.setattr(variational.VariationalAdapter, "fetch",
                        lambda self: self.parse(variational_raw, now=0.0))
    monkeypatch.setattr(risex.RisexAdapter, "fetch",
                        lambda self: self.parse(risex_raw, now=0.0))

    # fixtures parse with now=0.0, so disable the staleness gate for this test
    rc = main(["--json", "--snapshot-root", str(tmp_path), "--max-age", "1e12"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert "rows" in payload and "calibration" in payload
    assert isinstance(payload["rows"], list)
    # rejected rows are included with reasons, not dropped
    assert any(r["passes"] is False and r["reject_reason"] for r in payload["rows"])


def _fixture_run(monkeypatch, hl_raw, lighter_funding_raw, lighter_books_raw,
                 variational_raw, risex_raw, *, references=True):
    """Wire all four adapters to the committed fixtures."""
    from funding_arb.venues import hyperliquid, lighter, variational, risex
    monkeypatch.setattr(hyperliquid.HyperliquidAdapter, "fetch",
                        lambda self: self.parse(hl_raw, now=0.0))
    monkeypatch.setattr(lighter.LighterAdapter, "fetch",
                        lambda self: self.parse(lighter_funding_raw, lighter_books_raw, now=0.0))
    monkeypatch.setattr(variational.VariationalAdapter, "fetch",
                        lambda self: self.parse(variational_raw, now=0.0))
    monkeypatch.setattr(risex.RisexAdapter, "fetch",
                        lambda self: self.parse(risex_raw, now=0.0))
    if references:
        monkeypatch.setattr(lighter.LighterAdapter, "fetch_references",
                            lambda self: self.reference_rates(lighter_funding_raw))
    else:
        def _boom(self): raise RuntimeError("reference endpoint down")
        monkeypatch.setattr(lighter.LighterAdapter, "fetch_references", _boom)


# --- I3: NaN is not JSON --------------------------------------------------

def test_json_output_never_contains_a_bare_nan(tmp_path, monkeypatch, capsys, hl_raw,
                                               lighter_funding_raw, lighter_books_raw,
                                               variational_raw, risex_raw):
    """A degraded run leaves the calibration numbers unavailable. Emitting them as
    bare NaN produces JSON that Go, serde and JSON.parse all reject, and this output
    is the seam a later executor reads."""
    _fixture_run(monkeypatch, hl_raw, lighter_funding_raw, lighter_books_raw,
                 variational_raw, risex_raw, references=False)
    rc = main(["--json", "--snapshot-root", str(tmp_path), "--max-age", "1e12"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "NaN" not in out and "Infinity" not in out

    def _reject(token):
        raise AssertionError(f"bare {token} in JSON output")

    payload = json.loads(out, parse_constant=_reject)
    assert payload["calibration"]["hl_cross_ratio"] is None
    assert payload["calibration"]["binance_anchor"] is None


# --- I4: degraded-run reporting must not contradict itself ----------------

def test_reference_failure_does_not_mark_the_venue_failed(hl_raw):
    """Its quotes arrived and are building rows; calling it a failed venue is a lie."""
    quotes, refs, failed, ref_failed = collect([_RefOnlyBroken(_quotes(hl_raw))],
                                               strict=False)
    assert len(quotes) > 0
    assert failed == []
    assert ref_failed == ["reffy"]

def test_references_from_two_adapters_are_merged_not_overwritten():
    adapters = [_Refs("a", {"binance": {"BTC": 1.0}}),
                _Refs("b", {"bybit": {"ETH": 2.0}, "binance": {"SOL": 3.0}})]
    _, refs, failed, ref_failed = collect(adapters, strict=False)
    assert refs == {"binance": {"BTC": 1.0, "SOL": 3.0}, "bybit": {"ETH": 2.0}}
    assert failed == [] and ref_failed == []

def test_skipped_calibration_checks_are_surfaced_in_json(tmp_path, monkeypatch, capsys,
                                                         hl_raw, lighter_funding_raw,
                                                         lighter_books_raw,
                                                         variational_raw, risex_raw):
    """ok:true with both primary checks silently skipped is the contradiction."""
    _fixture_run(monkeypatch, hl_raw, lighter_funding_raw, lighter_books_raw,
                 variational_raw, risex_raw, references=False)
    main(["--json", "--snapshot-root", str(tmp_path), "--max-age", "1e12"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["reference_failed_venues"] == ["lighter"]
    assert "lighter" not in payload["failed_venues"]
    skipped = payload["calibration"]["skipped"]
    assert any("mirror" in s for s in skipped)
    assert any("binance" in s for s in skipped)
    assert payload["calibration"]["failures"] == []

def test_table_mode_prints_calibration_and_names_skipped_checks(
        tmp_path, monkeypatch, capsys, hl_raw, lighter_funding_raw,
        lighter_books_raw, variational_raw, risex_raw):
    """Without this, a run where the guard never executed looks identical to a
    run where it passed."""
    _fixture_run(monkeypatch, hl_raw, lighter_funding_raw, lighter_books_raw,
                 variational_raw, risex_raw, references=False)
    rc = main(["--snapshot-root", str(tmp_path), "--max-age", "1e12"])
    assert rc == 0
    cap = capsys.readouterr()
    assert "calibration:" in cap.out
    assert "SKIPPED" in cap.out
    assert "skipped:" in cap.out
    assert "reference rates unavailable from: lighter" in cap.err

def test_table_mode_calibration_shown_on_a_healthy_run(tmp_path, monkeypatch, capsys,
                                                       hl_raw, lighter_funding_raw,
                                                       lighter_books_raw,
                                                       variational_raw, risex_raw):
    _fixture_run(monkeypatch, hl_raw, lighter_funding_raw, lighter_books_raw,
                 variational_raw, risex_raw, references=True)
    assert main(["--snapshot-root", str(tmp_path), "--max-age", "1e12"]) == 0
    out = capsys.readouterr().out
    assert "calibration: ok" in out
    assert "SKIPPED" not in out, "nothing was skipped on a healthy run"

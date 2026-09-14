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

def _quotes(hl_raw):
    from funding_arb.venues.hyperliquid import HyperliquidAdapter
    return HyperliquidAdapter().parse(hl_raw, now=0.0)

def test_failed_venue_degrades_rather_than_crashing(hl_raw):
    quotes, refs, failed = collect([_Good(_quotes(hl_raw)), _Bad()], strict=False)
    assert failed == ["bad"]
    assert len(quotes) > 0

def test_all_venues_failing_yields_empty_not_exception():
    quotes, refs, failed = collect([_Bad()], strict=False)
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

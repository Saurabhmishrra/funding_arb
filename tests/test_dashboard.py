import json
import os
import shutil

import pytest

import make_dashboard as dashboard

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def row(rid, ts, version=2):
    return dict(run_id=rid, ts=ts, schema_version=version, base="BTC",
                short_venue="lighter", long_venue="risex", passes=True,
                gross_apr=.1, rt_cost=.001, net_apr=.05, breakeven_days=1,
                min_hold_days=.05, min_oi_usd=1e6, hold_days=7, tags=[],
                reject_reason=None)


def setup(monkeypatch, tmp_path, rows, status=None):
    monkeypatch.setattr(dashboard, "HERE", str(tmp_path))
    folder = tmp_path / "snapshots"
    folder.mkdir()
    (folder / "2026-09.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    if status:
        (folder / "latest-run.json").write_text(json.dumps(status))


def test_old_calculations_do_not_count_as_persistence(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path, [row("old", 1, 1), row("new", 1000)])
    data = dashboard.build_data()
    assert len(data["runs"]) == 1
    assert data["always_n"] == 0
    assert data["schema_version"] == 2


def test_failed_collection_hides_previous_candidates(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path, [row("r1", 1000)],
          dict(run_id="r2", ts=2000, state="failed"))
    data = dashboard.build_data()
    assert data["top"] == []
    assert data["status"]["state"] == "failed"


def test_successful_empty_collection_hides_previous_candidates(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path, [row("r1", 1000)],
          dict(run_id="r2", ts=2000, state="ok", rows=0))
    assert dashboard.build_data()["top"] == []


def test_payload_cannot_end_script_element():
    html = dashboard.render({"base": "</script><script>alert(1)</script>"})
    assert "</script><script>alert(1)" not in html
    assert "\\u003c/script>" in html


def gap_row(rid, ts, s_mark, l_mark, s_interval=3600):
    return dict(run_id=rid, ts=ts, schema_version=2, base="BTC",
                short_venue="variational", long_venue="hyperliquid", passes=True,
                gross_apr=.1, rt_cost=.001, net_apr=.05, breakeven_days=1,
                min_hold_days=.05, min_oi_usd=1e6, hold_days=7, tags=[],
                reject_reason=None, short_mark=s_mark, long_mark=l_mark,
                short_apr=0.0, long_apr=0.0, short_multiplier=1, long_multiplier=1,
                short_native_interval_s=s_interval, long_native_interval_s=3600)


def test_gaps_come_from_the_latest_run(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path, [gap_row("r1", 1000, 103.0, 100.0)])
    g = dashboard.build_data()["gaps"]
    assert g["current"] is True and g["rows"][0]["gap_pct"] == pytest.approx(3.0)


def test_failed_collection_hides_gaps(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path, [gap_row("r1", 1000, 103.0, 100.0)],
          dict(run_id="r2", ts=2000, state="failed"))
    assert dashboard.build_data()["gaps"] == {
        "current": False, "rows": [], "different_products": []}


@pytest.mark.parametrize("t2, flagged", [(90_000, False), (80_000, True)])
def test_interval_lookback_is_24_hours(monkeypatch, tmp_path, t2, flagged):
    setup(monkeypatch, tmp_path, [gap_row("r1", 0, 101.0, 100.0, 14400),
                                  gap_row("r2", t2, 101.0, 100.0, 3600)])
    flags = dashboard.build_data()["gaps"]["rows"][0]["intervals"]
    assert flags == ([{"venue": "variational", "was_h": 4, "now_h": 1}] if flagged else [])


def test_live_records_produce_gaps(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path, [gap_row("r1", 1000, 101.0, 100.0)])
    live = [gap_row("live1", 2000, 103.0, 100.0)]
    g = dashboard.build_data(live=live, live_status={"run_id": "live1", "state": "ok", "rows": 1})["gaps"]
    assert g["rows"][0]["gap_pct"] == pytest.approx(3.0)


def sample(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path, [gap_row("r1", 1000, 103.0, 100.0)])
    # setup() points HERE at tmp_path, and render() reads the template from HERE.
    shutil.copy(os.path.join(REPO, "dashboard_template.html"), tmp_path)
    return dashboard.build_data()


def test_artifact_render_has_no_document_head(monkeypatch, tmp_path):
    html = dashboard.render(sample(monkeypatch, tmp_path), for_artifact=True)
    assert "<!doctype" not in html.lower()
    assert "<title>Funding Carry Desk</title>" in html[:8192]


def test_standalone_render_keeps_doctype(monkeypatch, tmp_path):
    assert "<!doctype html>" in dashboard.render(sample(monkeypatch, tmp_path))[:300].lower()


def test_price_gaps_section_comes_first(monkeypatch, tmp_path):
    html = dashboard.render(sample(monkeypatch, tmp_path))
    assert html.index("<h2>Price gaps</h2>") < html.index("Does the edge survive?")


def test_candidates_table_says_buy_on_sell_on(monkeypatch, tmp_path):
    html = dashboard.render(sample(monkeypatch, tmp_path))
    assert "Buy on" in html and "Sell on" in html and "Short leg" not in html

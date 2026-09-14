import json

import make_dashboard as dashboard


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

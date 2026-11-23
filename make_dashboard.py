"""Render snapshots/*.jsonl into a standalone dashboard page. Idempotent: re-run any time."""
from __future__ import annotations

import collections
import glob
import json
import os
import re
import time

from funding_arb.gaps import build_gaps

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")


def load_runs() -> tuple[list[str], dict, dict]:
    rows = []
    for p in sorted(glob.glob(os.path.join(HERE, "snapshots", "*.jsonl"))):
        with open(p) as fh:
            rows += [json.loads(l) for l in fh if l.strip()]
    by_run = collections.defaultdict(list)
    for r in rows:
        by_run[r["run_id"]].append(r)
    # Old calculations must not contribute to the persistence of corrected signals.
    if any(r.get("schema_version") == 2 for r in rows):
        by_run = {k: v for k, v in by_run.items()
                  if all(r.get("schema_version") == 2 for r in v)}
    ordered = sorted(by_run, key=lambda k: min(x["ts"] for x in by_run[k]))
    # Collapse runs fired within 60s of each other — those are manual/verification
    # doubles, not separate observations of the market.
    kept: list[tuple[str, float]] = []
    for rid in ordered:
        t = min(x["ts"] for x in by_run[rid])
        if kept and t - kept[-1][1] < 60:
            kept[-1] = (rid, t)
        else:
            kept.append((rid, t))
    return [r for r, _ in kept], {r: t for r, t in kept}, by_run


def build_data(live: list[dict] | None = None,
               live_status: dict | None = None) -> dict:
    """Aggregate snapshot history into the shape the page renders.

    `live` is an in-memory record set from a scan that was NOT written to disk —
    the live server polls far too often to persist every scan, so it hands its
    latest run in here and lets the on-disk history supply persistence.
    """
    runs, times, by_run = load_runs()
    if live:
        rid = live[0]["run_id"]
        by_run[rid] = live
        times[rid] = min(x["ts"] for x in live)
        runs = [r for r in runs if r != rid] + [rid]
    if not runs:
        raise SystemExit("no snapshots yet — run `python3 -m funding_arb.cli` first")

    def passing_set(rid):
        return {(x["base"], x["short_venue"], x["long_venue"])
                for x in by_run[rid] if x["passes"]}

    history = []
    for i, rid in enumerate(runs):
        g = by_run[rid]
        d = {"t": int(times[rid]), "total": len(g),
             "passing": sum(1 for x in g if x["passes"])}
        if i:
            prev, cur = passing_set(runs[i - 1]), passing_set(rid)
            d.update(kept=len(prev & cur), new=len(cur - prev), dropped=len(prev - cur))
        history.append(d)

    latest = by_run[runs[-1]]
    if live:
        status = live_status
    else:
        status_path = os.path.join(HERE, "snapshots", "latest-run.json")
        status = json.load(open(status_path)) if os.path.exists(status_path) else None
    current = not status or status.get("run_id") == runs[-1]
    earlier = [by_run[r] for r in runs[:-1] if times[runs[-1]] - times[r] <= 86_400]
    gaps = ({"current": True, **build_gaps(latest, earlier)} if current
            else {"current": False, "rows": [], "different_products": []})
    top = sorted((x for x in latest if x["passes"] and current), key=lambda x: -x["net_apr"])[:18]

    def row(x):
        return {"base": x["base"], "s": x["short_venue"], "l": x["long_venue"],
                "gross": round(x["gross_apr"] * 100, 1),
                "rt": round(x["rt_cost"] * 100, 3),
                "be": None if x["breakeven_days"] is None else round(x["breakeven_days"], 2),
                "hold": round(x["min_hold_days"], 2),
                "net": round(x["net_apr"] * 100, 1),
                "hold_days": x.get("hold_days"),
                "tags": x["tags"], "oi": int(x["min_oi_usd"])}

    sets = [passing_set(r) for r in runs]
    always = sorted(set.intersection(*sets)) if len(sets) > 1 else []

    pairs = collections.Counter(
        tuple(sorted((x["short_venue"], x["long_venue"]))) for x in latest)
    ppass = collections.Counter(
        tuple(sorted((x["short_venue"], x["long_venue"]))) for x in latest if x["passes"])

    def reason(x):
        r = (x["reject_reason"] or "").split(":")[0]
        return "net APR <= 0" if r.startswith("net APR") else r

    return {
        "generated": int(time.time()),
        "mode": "live" if live else "snapshot",
        "schema_version": latest[0].get("schema_version", 1),
        "status": status,
        "hold_days": latest[0].get("hold_days"),
        "latest_t": int(times[runs[-1]]),
        "data_t": min(min(x.get("short_fetched_at", x["ts"]),
                          x.get("long_fetched_at", x["ts"])) for x in latest),
        "span_h": round((times[runs[-1]] - times[runs[0]]) / 3600, 1),
        "runs": history,
        "top": [row(x) for x in top],
        "gaps": gaps,
        "total_rows": len(latest),
        "passing": sum(1 for x in latest if x["passes"]),
        "always_n": len(always),
        "always": [list(a) for a in always[:12]],
        "tags": dict(collections.Counter(t for x in latest for t in x["tags"])),
        "reject": dict(collections.Counter(reason(x) for x in latest if not x["passes"]).most_common(5)),
        "pairs": [{"pair": "/".join(k), "rows": v, "passing": ppass.get(k, 0)}
                  for k, v in sorted(pairs.items(), key=lambda kv: -kv[1])],
    }


def render(data: dict, for_artifact: bool = False) -> str:
    tpl = open(os.path.join(HERE, "dashboard_template.html")).read()
    if for_artifact:
        # The claude.ai viewer wraps the page in its own document skeleton.
        tpl = re.sub(r"<!--standalone-->.*?<!--/standalone-->\n?", "", tpl, flags=re.S)
    # Do not let an upstream ticker terminate the inline script element.
    encoded = json.dumps(data, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")
    return tpl.replace("/*__DATA__*/null", encoded)


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    d = build_data()
    path = os.path.join(OUT, "dashboard.html")
    with open(path, "w") as fh:
        fh.write(render(d))
    print(f"wrote {path}  ({len(d['runs'])} runs, {d['span_h']}h span, "
          f"{d['passing']}/{d['total_rows']} passing)")
    artifact = os.path.join(OUT, "artifact.html")
    with open(artifact, "w") as fh:
        fh.write(render(d, for_artifact=True))
    print(f"wrote {artifact}")

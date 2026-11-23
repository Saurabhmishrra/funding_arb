from __future__ import annotations

"""Cross-venue price gaps from one run's snapshot records. Pure: no I/O."""

MIN_GAP = 0.005
MISMATCH_GAP = 0.5
MAX_ROWS = 15
NO_FUNDING_EPS_H = 0.001

_REQUIRED = ("short_mark", "long_mark", "short_apr", "long_apr", "short_multiplier", "long_multiplier")


def _leg(rec: dict, side: str) -> dict:
    """One leg's per-unit bid/ask; falls back to the mark for both when either is missing."""
    mult = rec[f"{side}_multiplier"] or 1
    bid, ask = rec.get(f"{side}_bid"), rec.get(f"{side}_ask")
    used_mark = bid is None or ask is None
    if used_mark:
        bid = ask = rec[f"{side}_mark"]
    return {
        "venue": rec[f"{side}_venue"],
        "symbol": rec.get(f"{side}_symbol"),
        "bid": bid / mult,
        "ask": ask / mult,
        "rate_h": rec[f"{side}_apr"] * 100 / 8760,
        "interval_s": rec.get(f"{side}_native_interval_s"),
        "mark": used_mark,
    }


def _candidate(rec: dict):
    """The best direction of this record's pair that clears MIN_GAP, or None."""
    if any(rec.get(k) is None for k in _REQUIRED):
        return None
    legs = (_leg(rec, "short"), _leg(rec, "long"))
    best = None
    for buy, sell in (legs, legs[::-1]):
        if buy["ask"] <= 0:
            continue
        gap = (sell["bid"] - buy["ask"]) / buy["ask"]
        if gap >= MIN_GAP and (best is None or gap > best["gap"]):
            best = {"gap": gap, "buy": buy, "sell": sell, "rec": rec}
    return best


def _interval_flags(rec: dict, venues: tuple, earlier: list) -> list:
    flags = []
    for venue in venues:
        now = _interval_of(rec, venue, rec["base"])
        if now is None:
            continue
        for run in reversed(earlier):
            was = next(
                (v for r in reversed(run) if (v := _interval_of(r, venue, rec["base"])) not in (None, now)),
                None,
            )
            if was is not None:
                flags.append({"venue": venue, "was_h": was / 3600, "now_h": now / 3600})
                break
    return flags


def _interval_of(rec: dict, venue: str, base: str):
    if rec.get("base") != base:
        return None
    for side in ("short", "long"):
        if rec.get(f"{side}_venue") == venue:
            return rec.get(f"{side}_native_interval_s")
    return None


def _row(c: dict, other_pairs: int, earlier: list) -> dict:
    buy, sell, rec = c["buy"], c["sell"], c["rec"]
    gap_pct = c["gap"] * 100
    net_h = sell["rate_h"] - buy["rate_h"]
    if abs(net_h) < NO_FUNDING_EPS_H:
        funding, hours = "none", None
    elif net_h < 0:
        funding, hours = "eats", gap_pct / -net_h
    else:
        funding, hours = "pays", None
    tags = rec.get("tags") or []
    return {
        "base": rec["base"],
        "buy_venue": buy["venue"],
        "buy_symbol": buy["symbol"],
        "sell_venue": sell["venue"],
        "sell_symbol": sell["symbol"],
        "buy_px": buy["ask"],
        "sell_px": sell["bid"],
        "gap_pct": gap_pct,
        "buy_rate_h": buy["rate_h"],
        "sell_rate_h": sell["rate_h"],
        "net_h": net_h,
        "hours": hours,
        "funding": funding,
        "mark": buy["mark"] or sell["mark"],
        "thin": "THIN" in tags,
        "screen": "SUSPECT" if "SUSPECT" in tags else "MIRRORED" if "MIRRORED" in tags else None,
        "intervals": _interval_flags(rec, (buy["venue"], sell["venue"]), earlier),
        "other_pairs": other_pairs,
        "oi": int(rec.get("min_oi_usd") or 0),
    }


def build_gaps(latest: list, earlier: list) -> dict:
    """One row per coin at its widest real gap, plus pairs too wide to be the same product.

    `earlier` is the record lists of kept runs inside the interval-change lookback, oldest first.
    """
    by_base: dict = {}
    different = []
    for rec in latest:
        c = _candidate(rec)
        if c is None:
            continue
        if c["gap"] > MISMATCH_GAP:
            different.append({
                "base": rec["base"],
                "buy_venue": c["buy"]["venue"],
                "sell_venue": c["sell"]["venue"],
                "gap_pct": c["gap"] * 100,
            })
            continue
        by_base.setdefault(rec["base"], []).append(c)
    rows = []
    for cands in by_base.values():
        top = max(cands, key=lambda c: c["gap"])
        rows.append(_row(top, len(cands) - 1, earlier))
    rows.sort(key=lambda r: r["gap_pct"], reverse=True)
    different.sort(key=lambda d: d["gap_pct"], reverse=True)
    return {"rows": rows[:MAX_ROWS], "different_products": different}

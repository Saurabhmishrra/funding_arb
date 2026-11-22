# Price-Gap Panel Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a Price gaps panel to the Funding Carry Desk, and republish its claude.ai page hourly.
Each row shows where to buy and where to sell at tradeable prices, the funding on each side, and the
hours until funding eats the gap.

**Architecture:**
- The scanner records the bid/ask that Hyperliquid and Variational already return.
- A new pure module, `funding_arb/gaps.py`, turns one run's pair records into one row per coin.
- `make_dashboard.py` adds its output to the page data, and the template renders it as the first
  section.
- The controller publishes the page and creates the hourly task at the end.

**Tech Stack:** Python 3.9.6 standard library, pytest, and one static HTML template with inline JS.

**Spec:** `docs/superpowers/specs/2026-11-23-price-gap-panel-design.md`

## Global Constraints

- Python 3.9.6, standard library only. Every module starts with `from __future__ import annotations`.
- `python3 -m pytest` passes after every task (offline). Live tests stay behind `-m live`.
- launchd runs `python3 -m funding_arb.cli` from this checkout every 30 minutes, so every commit must
  leave it working.
- Snapshot records only gain fields. `schema_version` stays 2.
- Prices compare per unit of base, so price ÷ multiplier.
- Rows are oriented by funding: the short leg is the higher APR. Gap logic must give the same answer
  whichever venue is the short leg.
- Funding per hour in % = APR × 100 / 8760. Positive means longs pay.
- Thresholds:
  - show gaps ≥ 0.5%, at most 15 rows
  - gaps > 50% go to "Probably different products"
  - |net| < 0.001%/h counts as no funding cost
  - Variational quotes older than 300 s count as missing
  - the interval-change lookback is 24 h
- The page is static, with no fetch. It works at about 400 px using the existing `.scroll` container,
  and uses the template's existing tokens (one warm-paper theme).
- The page uses plain words: "Buy on" and "Sell on". No SUSPECT or MIRRORED code words appear in the
  new panel.

## Review Focus

1. **Bad bid/ask from a venue.** A venue sends a crossed, zero, non-numeric or missing bid/ask. That
   leg falls back to its mark, with no crash and no fake gap. Test: Task 1,
   `test_bad_bid_ask_is_dropped`.
2. **Old or partial records.** Records written before this change have no bid/ask, so they use the
   mark. Records missing a mark, APR or multiplier are skipped and never raise. Test: Task 2,
   `test_records_missing_prices_are_skipped`.
3. **The local live view.** `serve_live.py` builds from in-memory records and must show the same
   panel. Test: Task 3, `test_live_records_produce_gaps`.
4. **A coin with both a mismatched pair (>50%) and a real pair.** The real pair still makes the row.
   Test: Task 2, `test_mismatch_pair_does_not_hide_real_pair`.
5. **The collector mid-branch.** After Task 1, a live scan exits 0 and its rows carry bid/ask. Check:
   Task 1, Step 5.

---

### Task 1: Scanner records bid/ask

**Files:**
- Modify: `funding_arb/venues/base.py` (`FundingQuote`, plus a new helper)
- Modify: `funding_arb/venues/hyperliquid.py`
- Modify: `funding_arb/venues/variational.py`
- Modify: `funding_arb/store.py` (`row_to_record`)
- Test: `tests/test_base.py`, `tests/test_hyperliquid.py`, `tests/test_variational.py`, `tests/test_store.py`

**Interfaces:**
- Produces `FundingQuote.bid: float | None = None` and `FundingQuote.ask: float | None = None`.
  - They are declared after `rate_basis_s`, in the same per-contract units as `mark_price`.
  - `__post_init__` raises `ValueError` unless both are None, or both are finite, > 0 and bid ≤ ask.
- Produces `clean_bid_ask(bid: Any, ask: Any) -> tuple[float | None, float | None]` in
  `funding_arb/venues/base.py`.
  - It returns two floats when both parse, are finite, are > 0 and bid ≤ ask.
  - Otherwise it returns `(None, None)` and never raises.
- Produces `QUOTE_MAX_AGE_S = 300` in `funding_arb/venues/variational.py`.
- Produces the record keys `short_bid`, `short_ask`, `long_bid` and `long_ask`, each a float or null.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_base.py
def test_clean_bid_ask_accepts_a_valid_quote():
    assert clean_bid_ask("99.5", "100") == (99.5, 100.0)

def test_bad_bid_ask_is_dropped():
    for bid, ask in [("101", "100"), ("0", "100"), (None, "100"), ("100", None),
                     ("nan", "1"), ("x", "1"), ("1", "inf")]:
        assert clean_bid_ask(bid, ask) == (None, None)

def test_quote_rejects_inconsistent_bid_ask():
    with pytest.raises(ValueError):
        make_quote(bid=2.0, ask=1.0)      # any valid FundingQuote kwargs plus these
    with pytest.raises(ValueError):
        make_quote(bid=1.0, ask=None)

# tests/test_hyperliquid.py
def test_impact_prices_become_bid_ask(hl_raw):
    btc = next(q for q in HyperliquidAdapter().parse(hl_raw, now=0.0) if q.base == "BTC")
    assert (btc.bid, btc.ask) == (77385.0, 77386.0)

def test_missing_impact_prices_leave_bid_ask_empty(hl_raw):
    raw = copy.deepcopy(hl_raw)
    raw[1][0].pop("impactPxs")            # index 0 is BTC
    btc = next(q for q in HyperliquidAdapter().parse(raw, now=0.0) if q.base == "BTC")
    assert (btc.bid, btc.ask) == (None, None)

# tests/test_variational.py
QUOTE_T = datetime(2026, 9, 13, 21, 21, 30, 696284, tzinfo=timezone.utc).timestamp()

def test_size_1k_quote_becomes_bid_ask(variational_raw):
    btc = next(q for q in VariationalAdapter().parse(variational_raw, now=QUOTE_T + 10)
               if q.base == "BTC")
    assert (btc.bid, btc.ask) == (77345.06, 77353.78)

def test_quote_older_than_300s_is_dropped(variational_raw):
    btc = next(q for q in VariationalAdapter().parse(variational_raw, now=QUOTE_T + 301)
               if q.base == "BTC")
    assert (btc.bid, btc.ask) == (None, None)

def test_listing_without_quotes_has_no_bid_ask():
    raw = {"listings": [{"ticker": "FOO", "name": "Foo", "mark_price": "10",
                         "funding_rate": "0.05", "funding_interval_s": 28800,
                         "base_spread_bps": "10",
                         "open_interest": {"long_open_interest": "100",
                                           "short_open_interest": "100"}}]}
    q = VariationalAdapter().parse(raw, now=0.0)[0]
    assert (q.bid, q.ask) == (None, None)

# tests/test_store.py   (extend _q to pass **kw through to FundingQuote)
def test_record_carries_bid_ask():
    rows = rank(enumerate_pairs([_q("lighter", 0.12, bid=77290.0, ask=77310.0),
                                 _q("risex", 0.0)]), now_ms=NOW_MS)
    rec = row_to_record(rows[0], run_id="r1")
    assert (rec["short_bid"], rec["short_ask"]) == (77290.0, 77310.0)
    assert (rec["long_bid"], rec["long_ask"]) == (None, None)
    json.dumps(rec, allow_nan=False)
```

- [ ] **Step 2: Run the tests and confirm they fail**
  - Run: `python3 -m pytest tests/test_base.py tests/test_hyperliquid.py tests/test_variational.py tests/test_store.py -q`
  - Expected: FAIL on the new tests, because `clean_bid_ask` and `bid` do not exist yet.

- [ ] **Step 3: Implement**
  - **`base.py`:** add the two fields, the `__post_init__` guard and `clean_bid_ask`.
  - **`hyperliquid.py`:** `bid, ask = clean_bid_ask(p[0], p[1])` when `ctx.get("impactPxs")` is a
    list of length 2, else `(None, None)`.
  - **`variational.py`:** take `quotes.size_1k.bid/ask` through `clean_bid_ask`.
    - Use `(None, None)` when `quotes`, `size_1k` or `updated_at` is missing, or when
      `now - updated_at > QUOTE_MAX_AGE_S`.
    - Parse `updated_at` (for example `2026-09-13T21:21:30.696284526Z`) in a helper
      `_quote_epoch(s: str | None) -> float | None`. It strips the `Z`, cuts the fraction to 6 digits
      and reads the time as UTC. Unparseable input gives None.
  - **`store.py`:** add the four keys from `s.bid`, `s.ask`, `l.bid` and `l.ask`.

- [ ] **Step 4: Run the full suite**
  - Run: `python3 -m pytest -q`
  - Expected: all pass, including the 169 earlier offline tests.

- [ ] **Step 5: Live smoke check (the collector must still work)**
  - Run: `python3 -m funding_arb.cli --json --no-snapshot > /tmp/fa_smoke.json; echo exit=$?`
  - Expected: `exit=0`. In the JSON rows, some Hyperliquid and some Variational legs have non-null
    `*_bid` and `*_ask`. Lighter and RISEx legs have null.

- [ ] **Step 6: Commit**

```bash
git add funding_arb/venues/base.py funding_arb/venues/hyperliquid.py funding_arb/venues/variational.py funding_arb/store.py tests/test_base.py tests/test_hyperliquid.py tests/test_variational.py tests/test_store.py
git commit -m "Record Hyperliquid and Variational bid/ask in snapshots"
```

---

### Task 2: Gap rows from one run's records

**Files:**
- Create: `funding_arb/gaps.py`
- Create: `tests/fixtures/ace_2026-11-22_runs.jsonl`. It holds the ACE rows of runs `b56a2bddb3db`
  (19:03 UTC), `8bbf6fe07c17` (19:33) and `ba0c6b3359eb` (20:54), copied verbatim from
  `snapshots/2026-11.jsonl`.
- Test: `tests/test_gaps.py`

**Interfaces:**
- Consumes: record dicts as written by `store.row_to_record`. The Task 1 keys may be absent.
- Produces: constants `MIN_GAP = 0.005`, `MISMATCH_GAP = 0.5`, `MAX_ROWS = 15` and
  `NO_FUNDING_EPS_H = 0.001`.
- Produces: `build_gaps(latest: list[dict], earlier: list[list[dict]]) -> dict`.
  - It returns `{"rows": [...], "different_products": [...]}`.
  - `earlier` holds the record lists of kept runs in the 24 h before `latest`, oldest first. The caller
    filters by time.
- Each row has these keys:
  - `base`, `buy_venue`, `buy_symbol`, `sell_venue`, `sell_symbol`
  - `buy_px` and `sell_px`: per unit of base, the ask where you buy and the bid where you sell
  - `gap_pct`, `buy_rate_h`, `sell_rate_h` and `net_h`: in %
  - `hours`: float or None
  - `funding`: `"eats"`, `"none"` or `"pays"`
  - `mark`: bool, True if either leg used its mark
  - `thin`: bool, `"THIN"` in tags
  - `screen`: `"SUSPECT"`, `"MIRRORED"` or None, from tags
  - `intervals`: a list of `{"venue", "was_h", "now_h"}`
  - `other_pairs`: int, the coin's other non-mismatch pairs ≥ 0.5%
  - `oi`: `int(min_oi_usd)`
- Each `different_products` item has `base`, `buy_venue`, `sell_venue` and `gap_pct`.

The algorithm, in the order the spec fixes:
1. Skip records missing any of `short_mark`, `long_mark`, `short_apr`, `long_apr`, `short_multiplier`
   or `long_multiplier`.
2. Build each leg's per-unit bid and ask from the record's bid/ask ÷ multiplier. When either is null,
   use mark ÷ multiplier for both.
3. Compute gap(X→Y) = (bid_Y − ask_X) / ask_X in both directions, and keep a direction only if it is
   ≥ `MIN_GAP`.
4. Pairs with gap > `MISMATCH_GAP` go to `different_products`. Then group the rest by base; the largest
   pair in each group is the row.
5. Sort the rows by gap, descending, and keep `MAX_ROWS`. `different_products` is sorted by gap,
   descending.
6. Funding:
   - net = sell venue's rate − buy venue's rate
   - `hours = gap_pct / -net_h` when `net_h < -NO_FUNDING_EPS_H`
   - `"none"` when `|net_h| < NO_FUNDING_EPS_H`, `"pays"` otherwise
7. Interval flags:
   - For each venue of the chosen pair, compare the interval in the latest run with the same venue
     and base in `earlier` (either leg).
   - The most recent earlier value that differs becomes `was_h`, written as interval_s / 3600.
   - If no earlier run has the coin, there is no flag.

- [ ] **Step 1: Copy the fixture**
  - Run: `grep -E '"run_id": "(b56a2bddb3db|8bbf6fe07c17|ba0c6b3359eb)"' snapshots/2026-11.jsonl | grep '"base": "ACE"' > tests/fixtures/ace_2026-11-22_runs.jsonl; wc -l tests/fixtures/ace_2026-11-22_runs.jsonl`
  - Expected: 3 lines.

- [ ] **Step 2: Write the failing tests**

```python
# tests/test_gaps.py — RUNS = fixture rows grouped by run_id; rec(...) builds a synthetic record
# from two leg dicts (venue, mark, apr; optional bid, ask, mult=1, interval=3600, symbol), tags, oi.
R1903, R1933, R2054 = "b56a2bddb3db", "8bbf6fe07c17", "ba0c6b3359eb"

def test_ace_1933_gap_on_marks_with_no_funding_cost():
    r = build_gaps(RUNS[R1933], [RUNS[R1903]])["rows"][0]
    assert (r["base"], r["buy_venue"], r["sell_venue"]) == ("ACE", "hyperliquid", "variational")
    assert r["gap_pct"] == pytest.approx(11.43, abs=0.05)
    assert r["mark"] is True and r["funding"] == "none" and r["hours"] is None

def test_ace_2054_funding_eats_gap_and_interval_flag():
    r = build_gaps(RUNS[R2054], [RUNS[R1903], RUNS[R1933]])["rows"][0]
    assert (r["buy_venue"], r["sell_venue"]) == ("hyperliquid", "variational")
    assert r["gap_pct"] == pytest.approx(9.97, abs=0.05)
    assert (r["buy_rate_h"], r["sell_rate_h"], r["net_h"]) == pytest.approx((-0.5, -2.0, -1.5))
    assert r["hours"] == pytest.approx(6.65, abs=0.05) and r["funding"] == "eats"
    assert {"venue": "variational", "was_h": 4, "now_h": 1} in r["intervals"]
    assert r["screen"] == "SUSPECT" and r["thin"] is True

def test_bid_ask_used_when_present():
    # variational bid 103 / ask 104, hyperliquid bid 99 / ask 100 -> buy HL @100, sell VAR @103
    r = build_gaps([rec(...)], [])["rows"][0]
    assert (r["buy_venue"], r["buy_px"], r["sell_venue"], r["sell_px"]) == ("hyperliquid", 100.0, "variational", 103.0)
    assert r["gap_pct"] == pytest.approx(3.0) and r["mark"] is False

def test_orientation_does_not_change_the_answer():
    # the same two legs with short/long swapped give identical buy/sell venues, prices and gap

def test_multiplier_normalised():
    # hyperliquid kPEPE mark 0.0100 mult 1000 vs lighter PEPE mark 0.0000100 -> rows == []

def test_overlapping_quotes_are_not_a_gap():
    # A bid 99 / ask 101, B bid 100 / ask 102 -> rows == []

def test_threshold_cap_and_order():
    # 20 coins with gaps 0.6%..2.5% plus coin LOW at 0.4% -> 15 rows, gaps descending, "LOW" absent

def test_mismatch_pair_does_not_hide_real_pair():
    # coin X: pair (lighter, variational) 900%, pair (lighter, hyperliquid) 5%
    out = build_gaps([...], [])
    assert [(r["base"], round(r["gap_pct"])) for r in out["rows"]] == [("X", 5)]
    assert [(d["base"], round(d["gap_pct"])) for d in out["different_products"]] == [("X", 900)]

def test_one_row_per_coin_counts_other_pairs():
    # coin on three venues with pair gaps 3% and 2% -> one row at 3%, other_pairs == 1

def test_funding_pays_you_too():
    # buy venue apr -17.52 (-0.2%/h), sell venue apr 8.76 (+0.1%/h) -> net +0.3, funding "pays", hours None

def test_interval_flag_needs_an_earlier_run_with_the_coin():
    # earlier runs hold other coins only -> intervals == []

def test_records_missing_prices_are_skipped():
    # one record without short_mark plus one valid 3% record -> exactly the valid row, no exception
```

- [ ] **Step 3: Run the tests and confirm they fail**
  - Run: `python3 -m pytest tests/test_gaps.py -q`
  - Expected: FAIL, because `funding_arb.gaps` does not exist.

- [ ] **Step 4: Implement `build_gaps` in `funding_arb/gaps.py`** (pure functions, no I/O)

- [ ] **Step 5: Run the full suite**
  - Run: `python3 -m pytest -q`
  - Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add funding_arb/gaps.py tests/test_gaps.py tests/fixtures/ace_2026-11-22_runs.jsonl
git commit -m "Compute cross-venue price gaps from run records"
```

---

### Task 3: Dashboard data carries the gaps

**Files:**
- Modify: `make_dashboard.py` (`build_data`)
- Test: `tests/test_dashboard.py`

**Interfaces:**
- Consumes: `funding_arb.gaps.build_gaps` (Task 2).
- Produces: `data["gaps"] = {"current": bool, "rows": [...], "different_products": [...]}`.
  - It uses the same `current` test as `top`. When that test fails, it is
    `{"current": False, "rows": [], "different_products": []}`.
  - `earlier` = the kept runs before the latest with `times[latest] - times[r] <= 86_400`, oldest
    first.

- [ ] **Step 1: Write the failing tests** (add a `gap_row(rid, ts, s_mark, l_mark, s_interval=3600)`
  helper with full price fields, Variational short and Hyperliquid long)

```python
def test_gaps_come_from_the_latest_run(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path, [gap_row("r1", 1000, 103.0, 100.0)])
    g = dashboard.build_data()["gaps"]
    assert g["current"] is True and g["rows"][0]["gap_pct"] == pytest.approx(3.0)

def test_failed_collection_hides_gaps(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path, [gap_row("r1", 1000, 103.0, 100.0)],
          dict(run_id="r2", ts=2000, state="failed"))
    assert dashboard.build_data()["gaps"] == {"current": False, "rows": [], "different_products": []}

def test_interval_lookback_is_24_hours(monkeypatch, tmp_path):
    # r1 at ts 0 with variational interval 14400; r2 at ts 90_000 with 3600 -> no flag
    # the same with r2 at ts 80_000 -> flag {"venue": "variational", "was_h": 4, "now_h": 1}

def test_live_records_produce_gaps(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path, [gap_row("r1", 1000, 101.0, 100.0)])
    live = [gap_row("live1", 2000, 103.0, 100.0)]
    g = dashboard.build_data(live=live, live_status={"run_id": "live1", "state": "ok", "rows": 1})["gaps"]
    assert g["rows"][0]["gap_pct"] == pytest.approx(3.0)
```

- [ ] **Step 2: Run the tests and confirm they fail**
  - Run: `python3 -m pytest tests/test_dashboard.py -q`
  - Expected: FAIL with `KeyError: 'gaps'`.

- [ ] **Step 3: Implement it in `build_data`.** The existing minimal `row()` records lack prices, and
  `build_gaps` skips them. The existing tests must stay green unchanged.

- [ ] **Step 4: Run the full suite**
  - Run: `python3 -m pytest -q`
  - Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add make_dashboard.py tests/test_dashboard.py
git commit -m "Add price gaps to the dashboard data"
```

---

### Task 4: Page shows the panel and writes an artifact-ready file

**Files:**
- Modify: `dashboard_template.html`
- Modify: `make_dashboard.py` (`render`, `__main__`)
- Test: `tests/test_dashboard.py`

**Interfaces:**
- Consumes: `data["gaps"]` (Task 3).
- Produces: `render(data: dict, for_artifact: bool = False) -> str`.
- Produces: `python3 make_dashboard.py` writes `out/dashboard.html` (standalone) and
  `out/artifact.html` (`for_artifact=True`).
- Wrap the template's first three lines (doctype, charset meta, viewport meta) in `<!--standalone-->`
  … `<!--/standalone-->`. `for_artifact=True` deletes that block, because the claude.ai viewer supplies
  its own document skeleton.

Page content. Copy in quotes is exact:
- **Section order:** status strip, safety line, **Price gaps** (new), Does the edge survive?,
  Indicative candidates, then Venue pairs / Why rows were rejected, then the footer.
- **Header sub:** "Cross-venue perpetual funding spreads and price gaps — Hyperliquid, Lighter,
  Variational, RISEx — indicative estimates after modeled base costs. Read-only; places no orders."
- **Price gaps lede:** "Coins priced differently on two venues, at prices you could trade: the ask
  where you buy, the bid where you sell. Buying the cheaper venue and selling the dearer one pays only
  if prices meet before funding eats the gap. The reverse earns the funding and loses the gap when
  prices meet. Lighter and RISEx publish only a mark price."
- **Columns** of `<tbody id="gapbody">`, inside a `.scroll` container:
  1. Coin
  2. Buy on
  3. Sell on
  4. Gap
  5. Funding /h (buy · sell)
  6. Net /h
  7. Funding eats the gap in
  8. Flags
- **Buy on / Sell on cells:**
  - venue display name (Hyperliquid, Variational, Lighter, RISEx), then the price to 4 significant
    figures
  - the venue symbol in brackets when it differs from the coin, e.g. "Hyperliquid (kPEPE)"
- **Net /h:** signed, with + or −.
- **Funding eats the gap in:** "6.7 h", "no funding cost now" or "funding pays you too".
- **Flags** as `.tag` chips:
  - "Variational now pays every 1h (was 4h)"
  - "mark price"
  - "thin"
  - "funding screen: spread too large to trust" (SUSPECT)
  - "funding screen: equal funding" (MIRRORED)
  - "+N more venue pairs"
- **Empty states:** "No gaps over 0.5% in the latest scan." When `gaps.current` is false, "No current
  scan to compare."
- **Different products,** only when the list is non-empty:
  - heading "Probably different products"
  - note "Gaps over 50% are almost always two different contracts or units, not a dislocation."
  - one line per item: "US500 — Lighter vs Variational, 901% apart"
- **Hiding:** `updateSafety` hides `gapbody` and the different-products list under the same `hide`
  condition as `tbody`.
- **Candidates table:**
  - "Short leg" / "Long leg" become "Buy on" (`r.l`) followed by "Sell on" (`r.s`)
  - the lede's "Short the higher-APR venue, long the lower." becomes "Buy on the lower-APR venue, sell
    on the higher."

- [ ] **Step 1: Write the failing tests**

```python
def sample():   # build_data() over one gap_row run, as in Task 3
    ...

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
```

- [ ] **Step 2: Run the tests and confirm they fail**
  - Run: `python3 -m pytest tests/test_dashboard.py -q`
  - Expected: FAIL on the four new tests.

- [ ] **Step 3: Implement the template and `render` changes**

- [ ] **Step 4: Run the full suite and build the page**
  - Run: `python3 -m pytest -q && python3 make_dashboard.py && ls -la out/dashboard.html out/artifact.html`
  - Expected: all tests pass, and both files are written.

- [ ] **Step 5: Commit**

```bash
git add dashboard_template.html make_dashboard.py tests/test_dashboard.py
git commit -m "Show price gaps first and say Buy on / Sell on"
```

---

### Task 5: Refresh only marks the page published after a publish

**Files:**
- Modify: `refresh_check.sh`
- Test: `tests/test_refresh_check.py`

**Interfaces:**
- **`./refresh_check.sh`** prints `UNCHANGED (...)`, `CHANGED (...)` or `GENFAIL`. GENFAIL exits 1.
  - On CHANGED it writes the new checksum to `out/.pending_publish`.
  - It never writes `out/.last_published`.
- **`./refresh_check.sh --mark-published`** moves `out/.pending_publish` to `out/.last_published` and
  prints `MARKED`. With no pending file, it prints `NOTHING PENDING` and exits 1.
- Using the pending checksum means a scan that lands between building and publishing is not marked
  as published.

- [ ] **Step 1: Write the failing tests.** Each test copies the script into `tmp_path` with a
  `snapshots/` file and a stub `make_dashboard.py` that writes `out/artifact.html`, then runs it with
  `subprocess`.

```python
def test_changed_does_not_mark_published(tmp_path): ...       # CHANGED; .last_published absent; .pending_publish present
def test_mark_published_then_unchanged(tmp_path): ...         # CHANGED, then --mark-published prints MARKED, then UNCHANGED
def test_failed_publish_retries_next_hour(tmp_path): ...      # CHANGED, no mark, then CHANGED again
def test_genfail_when_build_fails(tmp_path): ...              # stub exits 1 -> "GENFAIL", exit code 1
def test_mark_without_pending_fails(tmp_path): ...            # "NOTHING PENDING", exit code 1
```

- [ ] **Step 2: Run the tests and confirm they fail**
  - Run: `python3 -m pytest tests/test_refresh_check.py -q`
  - Expected: FAIL. `.last_published` is written, and `--mark-published` is unknown.

- [ ] **Step 3: Implement the split in `refresh_check.sh`** (POSIX sh, as now)

- [ ] **Step 4: Run the full suite**
  - Run: `python3 -m pytest -q`
  - Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add refresh_check.sh tests/test_refresh_check.py
git commit -m "Mark the page published only after a successful publish"
```

---

### Task 6: Verify, publish, schedule (controller only; no implementer)

- [ ] Run `python3 -m pytest -q`, then `./refresh_check.sh`. Expected: all pass, then `CHANGED`.
- [ ] Open `out/dashboard.html` in the browser pane at desktop width and at 400 px. Check that the
  panel's top rows match a fresh read of Hyperliquid and Variational for one coin.
- [ ] Read the live artifact, read `out/artifact.html`, and publish it to
  https://claude.ai/artifact/Ck7zJM7FtLZ7u2wdFEcqZD, keeping the title and icon. Then run
  `./refresh_check.sh --mark-published`. Expected: `MARKED`.
- [ ] Create the hourly scheduled task on Haiku, with working directory `~/Experiments/funding_arb`.
  Its prompt is the spec's Publishing steps, publishing `out/artifact.html`. Run it once. Expected:
  `UNCHANGED`, or a successful republish followed by `MARKED`. If Haiku fails, switch the task to
  Sonnet.
- [ ] Use superpowers:finishing-a-development-branch, and ask the user whether to merge `price-gaps`
  into `main`.

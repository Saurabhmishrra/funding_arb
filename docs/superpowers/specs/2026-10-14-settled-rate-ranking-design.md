# Settled-rate ranking and verification fixes — design

Date: 2026-10-14. Branch: `settled-ranking`. Status: **awaiting review** (Section 1 approved in
chat; Sections 2–3 written while the user was away and not yet reviewed).

## 1. Intent

**What the user asked for:** rank on funding that actually gets paid instead of the in-progress
rate the venues display, and verify the existing code ("written by Opus 5, a lot has moved") —
adding verification checks where needed. The user chose to have Claude build all of it (the
Python learning protocol is set aside for this project, by explicit choice), Approach A, and a
separate tier for Variational.

**Success means:**
1. A settled-tier row's gross APR is exactly the difference of the two legs' trailing-24h settled
   means — a number that was paid, not one that might be.
2. The dashboard grades its own past rankings: what the top rows promised vs what then settled.
3. Two different assets sharing a ticker can no longer form a ranked pair.
4. One malformed market no longer drops an entire venue.
5. The hourly collector still finishes well inside its hour, and quotes are still <120s old when
   ranked.

**Assumptions (not stated by the user):** the default 7-day hold stays; ~10 rows is the right
"top" for grading; 60 days of settled history is enough to keep.

## 2. Evidence this design rests on

All measured 2026-10-13/14 against live APIs; scripts were ad hoc (scratchpad), not committed.

- **Displayed ≠ paid, and the gap closes as the hour runs down.** Lighter CASHCAT, n≈90: median
  paid/displayed 0.38 (sampled minute 0–14), 0.58 (15–29), 0.79 (30–44), 0.99 (45–59). Scans fire
  at random minutes.
- **What each venue's "current" rate is:** Hyperliquid `metaAndAssetCtxs.funding` and Lighter
  `funding-rates` are in-progress. **RISEx `current_funding_rate` equals its latest settlement
  record in 40/40 active markets — it is already settled.** Today's ranking therefore compares a
  settled RISEx number with mid-hour HL/Lighter numbers.
- **Backtest, 87 past scanner runs, top-10 rows, 7-day hold, settled payouts:**

  | Ranking | Promised | Paid | Paid/promised | Net of fees |
  |---|---|---|---|---|
  | Displayed (today) | 84.9% | 9.6% | 0.11 | 4.6% |
  | Last settled hour | 82.3% | 10.0% | 0.12 | 5.1% |
  | **Trailing 24h settled** | 53.0% | 10.6% | **0.20** | 5.6% |
  | Trailing 72h settled | 45.7% | 9.8% | 0.22 | 5.0% |

  A settled basis makes the promise ~2× more honest; it does not find better trades. Even the
  best estimator overstates the 7-day payout ~5×, which is why the scoreboard (§5) is in scope.
  One month, overlapping windows, Variational excluded (no history).
- **Units re-verified independently:** Lighter 8h basis (late-hour paid/displayed 0.99 under
  /8); Variational annualized (its docs: interest fixed at 0.00125%/h = 10.95% APR, and 311/570
  listings sit exactly there); HL hourly (`fundingHistory` 0.0000125); RISEx self-check passes.
- **Variational mechanics (docs):** funding window matches Bybit/Binance (1–8h); on an 8h
  window "hours 1–7 the hourly funding rate will be 0" and the whole window is charged in hour 8.
  94/246 8h-window listings read exactly 0 right now. Swaps ("Swap on …") use a different funding
  mechanism; 15 of them report `funding_interval_s: 0`, which the adapter currently turns into 8h.
- **Defects found in the live audit:** US500 is 7,799.6 on Lighter and 778.03 on Variational
  (10×) and is still paired; Lighter MKR has mark 0.00 and would drop all of Lighter if it were
  active (HL/Lighter/Variational raise inside the per-market loop; RISEx already skips per market).

## 3. Section 1 — Settled-history layer (approved)

New module `funding_arb/settled.py` owns settled history; venue specifics stay in the adapters.

- **Fetchers.** Each of Lighter, Hyperliquid and RISEx gains `settled_markets() -> {base: key}`
  (market_id / coin / market_id), `fetch_settled(key, since_s)` and a pure
  `parse_settled(raw) -> {hour_end_epoch_s: signed_hourly_fraction}`; positive = longs pay.
  - Lighter `GET /api/v1/fundings?market_id=&resolution=1h&start_timestamp=&end_timestamp=&count_back=`
    — `rate` is % per hour, `direction:"long"` = longs pay, `timestamp` labels the hour's END.
    One call returns ≤750 rows.
  - Hyperliquid `{"type":"fundingHistory","coin":…,"startTime":ms}` — fraction per hour, `time`
    is the settlement hour mark; ≤500 rows per call, paginate on the last `time`+1.
  - RISEx `GET /v1/markets/id/{market_id}/funding-rate-history?start_time=ns&page=n` —
    `funding_rate` fraction per hour, `end_time` ns; page until empty.
- **Discovery.** From the three venues' market lists (Lighter: `status == "active"`, not
  `force_reduce_only`, not `hidden`; HL: not `isDelisted`; RISEx: `active`), every base present on
  ≥2 of the three history venues (~100 today), keyed with the same `canon_symbol` as quotes.
- **Cache.** `snapshots/settled/<venue>.json`: `{base: {hour_end: rate}}`, written atomically
  (temp file + `os.replace`), pruned to 60 days (~4MB/venue). Cold start backfills 31 days so the
  scoreboard can grade existing scans. Incremental runs fetch from the newest cached hour minus
  2h of overlap; newer records overwrite older ones for the same hour. A corrupt cache file is set
  aside (renamed `*.corrupt-<ts>`) with a warning and rebuilt — never a crash.
- **Pacing.** Hyperliquid: weight-aware limiter, weight = 20 + ceil(items/20), budget
  1,000/min (headroom under the 1,200 limit) — ~2 min per hourly run, ~8 min for the backfill.
  Lighter and RISEx: 0.1s between calls. Clock and sleep are injectable for tests.
- **Order.** Settled refresh runs **before** quote collection so pacing cannot age quotes past
  `MAX_AGE_S`. `serve_live.py` refreshes at most once per settlement hour.
- **API.** `trailing_apr(venue, base, now, hours=24)` = mean of the last 24 settled hourly
  fractions × 8760; `None` unless all 24 are present and the newest is ≤2h old.
  `last_settled_apr(...)` = the newest hour × 8760 (display only).
- **Failure.** History never fails a run: a failed market is skipped with a named stderr warning;
  a failed venue keeps serving from cache until its newest hour is >2h old, after which its pairs
  drop to the unsettled tier with the reason recorded.

## 4. Section 2 — Ranking, tiers and verification fixes

### 4.1 Tiers

New step `apply_settled(rows, history, now) -> list[SpreadRow]` between `enumerate_pairs` and
`rank`:

- **Settled tier** — both legs have a `trailing_apr`. The row is **re-oriented by the settled
  rates** (short the leg with the higher 24h settled mean — this can be the opposite of the
  displayed orientation), `gross_apr = short_settled − long_settled`, `basis = "settled_24h"`,
  `mirrored = gross < MIRROR_EPS`.
- **Unsettled tier** — any leg without a usable `trailing_apr`: every Variational leg, new
  listings with <24h of history, stale history. Keeps the displayed orientation and gross,
  `basis = "displayed"`, and records `unsettled_reason` (e.g. `"variational: no settlement
  history"`, `"lighter: 9h of history"`, `"hyperliquid: history 3h stale"`).

`SpreadRow` gains `tier`, `basis`, `short_settled_apr`, `long_settled_apr`, `unsettled_reason`
(all defaulted, so existing constructors keep working). `rank()` keeps its formula —
`net = gross − 365·rt/hold` — because gross already follows the basis. The two tiers are never
interleaved in output: every table, the CLI and the dashboard list the settled tier first and
the unsettled tier in its own section.

### 4.2 Gates

Reject precedence: **MISMATCH** → MIRRORED → SUSPECT → THIN → asset class → TIMING → net ≤ 0.

- **MISMATCH (new):** per-unit marks (`mark_price / multiplier`) differ by more than 5% →
  tag and reject (`"MISMATCH: lighter 7799.6 vs variational 778.03 per unit — not the same
  asset"`). Live today: only US500 (10×) exceeds it; the worst crypto pair is under 3%.
- **ZERO_LEG:** only meaningful on the displayed basis; not applied to settled-tier rows (an
  average of 24 settlements that is exactly zero is real information, not an uninitialized field).
- SUSPECT / THIN / TIMING / asset class: unchanged.

### 4.3 Adapter fixes

- **Per-market isolation** (Hyperliquid, Lighter, Variational): building one market's quote is
  wrapped so `ValueError` / `KeyError` / `TypeError` skips that market with a named stderr
  warning. If every market is skipped the venue returns empty and `collect()` reports it failed,
  as today — a global API change stays loud.
- **Lighter:** skip `market_config.hidden`; skip `market_config.funding_fee_discounts_enabled`
  (the discount size is not published, so the payout is unknown — fail closed). Both are false
  on every market today.
- **Variational:** skip listings whose `funding_interval_s` is 0 or missing (swaps; different
  funding mechanism per the docs) instead of inventing an 8h interval.
- **Rate kind:** `FundingQuote` gains `rate_kind: "in_progress" | "settled"`. RISEx is
  `"settled"`; the others `"in_progress"`. Recorded per leg so a displayed comparison can say
  what it is mixing.

### 4.4 Output

- **Snapshot schema 3.** Adds `tier`, `basis`, `short_settled_apr`, `long_settled_apr`,
  `short_rate_kind`, `long_rate_kind`, `unsettled_reason`. `short_apr`/`long_apr` remain the
  displayed quotes; `gross_apr`/`net_apr` follow `basis`. Consumers must not assume
  `short_apr > long_apr` on settled rows. Schema-2 rows remain readable and are treated as
  `basis = "displayed"`.
- **CLI.** The table prints "SETTLED — ranked on trailing-24h settled funding" and then
  "UNSETTLED — displayed rate, not comparable" as two blocks. `--json` rows carry the tier
  fields. New flag `--no-settled-refresh` reads the cache as-is (offline runs, tests,
  `serve_live.py`).
- **`refresh_check.sh`:** label the state value as bytes, not rows.

## 5. Section 3 — Scoreboard, dashboard, live view, testing

### 5.1 Scoreboard (`funding_arb/scoreboard.py`)

Pure function `grade(records, history, top=10)`:

- A run is gradeable once `run_ts + hold_days` is at or before the newest settled hour of the
  venues involved.
- For each gradeable run, take its top `top` passing rows **of the ranking tier**: settled tier
  for schema 3, all passing rows for schema 2 (which grades the old displayed ranking — the
  before/after comparison comes for free).
- For each row: **paid** = mean over the hold window of `short_leg_rate − long_leg_rate` in the
  row's own direction, × 8760. The window is the `N = round(hold_days × 24)` settlement hours
  starting with the first hour-end strictly after `run_ts`. A spread that flips during the hold counts against the row. Rows without full coverage
  — every Variational leg — are counted as ungradeable, never as zero.
- **Promised** = the row's `gross_apr`. **Net paid** = paid − 365·rt/hold.
- Output per ranking basis: runs graded, rows graded, rows ungradeable, mean promised, mean
  paid, paid/promised, net paid, share of rows net-positive.

### 5.2 Dashboard

Keeps the warm-paper theme and single-file publish. Sections, top to bottom:

1. Masthead strip, adding settled-cache freshness (newest settled hour per venue).
2. **Promise vs paid** — the scoreboard, displayed basis vs settled basis side by side. This
   replaces "Does the edge survive?", which used cross-scan persistence as a proxy for exactly
   this.
3. **Settled candidates** — symbol, short/long venue, each leg's 24h settled APR and last
   settled hour, gross, round trip, breakeven, net, flags. Displayed rates shown small, for
   context.
4. **Unsettled** — the Variational tier (and short-history listings) with displayed rates, the
   reason column, and a one-line explanation of why these numbers are not comparable.
5. Venue pairs and rejection reasons (MISMATCH added).

`make_dashboard.py` loads the settled cache for the scoreboard and handles mixed schema 2/3
records.

### 5.3 Live view

`serve_live.py` refreshes the settled cache at most once per settlement hour (≥3 min after the
hour mark, giving venues time to publish), runs quotes every 60s with `--no-settled-refresh`,
and renders both tiers. The settled tier changes hourly; the live cadence matters for the
unsettled tier and for marks, OI and costs.

### 5.4 Testing

- **Parsers:** fixtures captured from each live history endpoint, trimmed; units, signs and
  hour-end labelling asserted per venue (Lighter `direction`, RISEx ns timestamps, HL ms).
- **Cache:** incremental merge with overlap, overwrite on the same hour, 60-day prune, atomic
  write, corrupt-file recovery.
- **`trailing_apr`:** exactly-24-hours rule, a gap → `None`, staleness → `None`.
- **`apply_settled`:** re-orientation when settled disagrees with displayed; tier reasons;
  Variational always unsettled.
- **Gates:** MISMATCH on the live US500 shape (10×) and not on a 2% crypto basis; precedence.
- **Adapters:** an active market with mark 0 is skipped and the venue survives; all-bad returns
  empty; Variational interval-0 skipped; Lighter hidden / discount skipped; RISEx rate_kind.
- **Pacing:** limiter weight arithmetic and budget with an injected clock.
- **Scoreboard:** a spread that flips sign mid-hold grades negative; partial coverage →
  ungradeable; mixed schema 2/3; the not-yet-matured boundary.
- **CLI:** end to end with fake adapters and a fake history; two-tier table; schema-3 JSON
  passes `allow_nan=False`.
- **Live (`-m live`):** one smoke test per history endpoint.
- Mutation check on MISMATCH and on settled re-orientation, as in the original build: break
  each guard and confirm a test fails.

## 6. Out of scope (follow-ups)

- Depth-aware costs. Variational now publishes `size_1k` / `size_100k` bid/ask (one thin
  listing is ~0.15% wide at the touch, ~14% at $100k); HL/Lighter/RISEx legs are charged the fee
  only. Separate project.
- Variational `quotes.updated_at` as a venue-declared freshness check.
- Market-hours calendars for RWA (Lighter's `trading_hours` exists but is empty everywhere).
- A calibrated "expected paid" figure (Approach C) — revisit once the scoreboard has measured
  paid/promised over more than one month.

## 7. Risks

- **API budget.** ~300 history calls per hourly run, and the HL limit is shared with any other
  HL client on the same IP. The limiter targets 1,000/min of the 1,200 budget.
- **First run is slow** (~8–10 min backfill). The launchd job tolerates it; `serve_live.py` must
  not block page startup on it (serve from cache, refresh in the background).
- **Lighter settlement label.** The hour-END reading rests on sign agreement (86/91 vs 78/92 for
  the start label) — strong but not documented. A fixture test pins it; a live test re-checks it.
- **Small evidence base.** The estimator choice (24h) rests on one month. The scoreboard
  exists partly so this choice can be re-checked on live data rather than trusted.

# Price-gap panel and hourly publishing for the Funding Carry Desk

Date: 2026-11-23. Status: draft for the user's approval.

## Intent

On 22 Nov 2026 ACE perps dislocated across venues after what looked like an exploit. Binance spot
deposits were closed and Gate halted trading. For more than three hours Variational traded 10–17% above
Hyperliquid.

The user traded the gap by hand, long Hyperliquid and short Variational. The trade lost when Bybit
switched ACE to hourly funding at −2%/h, and Variational copied it. Before 20:00 UTC Variational charged
−0.5%/h, the same as Hyperliquid.

The tracker held every number needed and still showed nothing. It rejected ACE on every run:
- as SUSPECT when the spread was above 500% APR
- as MIRRORED when the funding rates matched

It also never compares prices across venues.

The user wants the Funding Carry Desk to surface gaps like this. For each one it should say where to
buy and where to sell, and what funding each side costs. It should be readable anywhere on its
claude.ai page, refreshed every hour.

## Goals

1. A **Price gaps** panel with one row per coin whose perp trades at different prices on two tracked
   venues (Hyperliquid, Variational, Lighter, RISEx). Gaps are measured at prices you could trade:
   buy at the ask on the cheaper venue, sell at the bid on the dearer one.
2. Each row shows:
   - buy venue and price, sell venue and price
   - gap %
   - funding per hour on each venue
   - net funding per hour for this position (earn or pay)
   - hours until funding eats the gap, when funding is against the position
   - flags
3. The panel includes rows the funding ranking rejects (SUSPECT, MIRRORED, THIN). Those are exactly
   the dislocations.
4. The existing funding table says **Buy on / Sell on** instead of long leg / short leg.
5. The claude.ai page refreshes hourly, republishing only when a new scan exists.

**Success:** on a night like 22 Nov, the published page shows:
- ACE as buy Hyperliquid, sell Variational, gap ≈ 10%
- funding −1.5%/h against this side, so funding eats the gap in about 6–7 h
- a flag when Variational's funding interval changed from 4h to 1h
- at 19:33 UTC, an 11% gap with equal funding on both venues

## Non-goals

- No verdict on which side will win. The page states what each side earns or pays and stops there.
- No orders, no alerts, no new venues. Bybit and Binance reference venues are a possible later step.
- No order-book depth beyond what venues already send in the calls the scanner makes.
- No change to the funding ranking's maths, costs or gates.

## Anti-goals

- Showing a gap without its funding cost. That was the 22 Nov trap.
- Hiding extreme rows from this panel.
- Breaking the 30-minute collector or the existing page sections.

## Constraints

- Python 3.9.6, standard library only, and `from __future__ import annotations` in every module.
  Offline fixture tests run with `python3 -m pytest`; live tests run behind `-m live`.
- launchd `com.mishy.funding-arb` runs `python3 -m funding_arb.cli` from this checkout every 30 minutes,
  so every commit must leave the collector working. The work happens on a branch in place, named
  `price-gaps` and cut from `main`, as the user prefers. No worktree.
- Snapshot records only gain fields. `schema_version` stays 2, because `make_dashboard.py` drops runs
  whose rows are not all schema 2. Older rows have no bid/ask and fall back to the mark price, labelled.
- Rows are oriented by funding: the higher-funding venue is the short leg. The panel orients by price
  instead, so it must rebuild both legs from either orientation. Filtering on one venue's role has
  produced fake results before.
- Prices are compared per unit of the base asset, so price ÷ multiplier. For example, Hyperliquid's
  kPEPE is 1,000 PEPE.
- The claude.ai page cannot fetch data, because its content security policy blocks it. It is a static
  page that Claude republishes. It must work at phone width and in both themes, using the template's
  existing tokens.
- The collector and the scheduled refresh both run only while this Mac is awake.

## Approaches considered

1. **Mark prices only.** This is a dashboard-only change. Rejected because marks aren't tradeable: at
   02:02 IST Variational's mark was 0.0679 while its sellable bid was 0.0694, an error of about 2% in
   every gap and level.
2. **Save the bid/ask that venues already send. Chosen by the user.**
   - Hyperliquid's `impactPxs` and Variational's `quotes.size_1k` arrive in the calls the scanner
     already makes, so no extra requests are needed.
   - Lighter and RISEx send only mark prices, so their rows use the mark and say so.
3. **Add Bybit and Binance as reference venues.** This would show what Variational copies and where
   price is set. It is the most work, with two new adapters, so it is deferred.

## Design (decided)

### Scanner

- `FundingQuote` gains `bid: float | None = None` and `ask: float | None = None`. Both are in the same
  per-contract units as `mark_price`. Both must be finite and > 0, with bid ≤ ask. Otherwise both are
  stored as None.
- **Hyperliquid adapter:** `impactPxs[0]` is the bid and `impactPxs[1]` is the ask. These are
  Hyperliquid's impact prices, for its impact size of a few thousand USD, so they are not touch prices.
- **Variational adapter:** `quotes.size_1k.bid` and `quotes.size_1k.ask`. Quotes are treated as missing
  when `quotes.updated_at` is more than 300 s older than the fetch time (my call).
- **Lighter and RISEx:** None.
- `store.row_to_record` adds `short_bid`, `short_ask`, `long_bid` and `long_ask`, with null when absent.

### Dashboard data (`make_dashboard.py`)

`build_data` gains a `gaps` list computed from the latest kept run, using every row whatever its tags.

- **Prices:** for each venue, the per-unit bid and ask, or the mark for both when bid/ask is missing.
- **Gap:** for venues X and Y, gap(X→Y) = (bid_Y − ask_X) / ask_X. Keep whichever direction is
  positive. If neither is, there is no gap.
- **One row per coin (my call):** a coin on several venues has a pair record for every venue pair. The
  row uses the pair with the largest positive gap, which is the best ask against the best bid across
  its venues. Funding and flags come from that pair. If other pairs for the same coin also clear 0.5%,
  the row says how many.
- **Which rows show:** gaps ≥ 0.5% (my call), sorted by size, at most 15 rows.
- **Probably different products (my call):** gaps above 50% are almost always a ticker or unit
  mismatch, not a dislocation.
  - In the 20:54 UTC run the largest gap was US500, Lighter against Variational, at 901%.
  - `normalize.py` already notes that Variational's SPX is the SPX6900 memecoin.
  - These rows go in a short "Probably different products" list under the table. They stay visible
    but never lead the main ranking.
- **Stale scans (my call):** the panel follows the same current-run rule as the funding table. When
  `latest-run.json` says the latest run failed, or that run is not the last kept run, the panel shows
  no rows and says why, with the scan time.
- **Funding per hour on a venue:** that leg's APR ÷ 8760. Positive means longs pay.
- **Net funding per hour for the position:** sell venue's rate − buy venue's rate.
  - Example, 22 Nov: buy HL at −0.5%/h, sell Variational at −2%/h, net = −1.5%/h.
- **Hours until funding eats the gap:**
  - When net < 0: gap ÷ |net|.
  - When |net| < 0.001%/h: the row reads "no funding cost now", as at 19:33 UTC on 22 Nov.
  - When net > 0: the row reads "funding pays you too".
- **Flags:**
  - *Interval changed (my call: 24 h lookback)*: a venue's `native_interval_s` for this base differs
    from its value in any kept run within the previous 24 h. It is shown as "now every 1h (was 4h)".
    - A coin absent from the earlier runs gets no flag.
    - Rendering a past run compares it only with runs before it.
  - *Mark price*: either venue lacks bid/ask.
  - *Thin*: the existing THIN tag.
  - *Rejected by funding screen*: SUSPECT or MIRRORED, shown plainly rather than as code words.

### Page (`dashboard_template.html`)

- **Price gaps** is the first section after the status strip, because it is the most time-sensitive.
- One-line lede: buying the cheaper venue and selling the dearer one pays only if prices meet before
  funding eats the gap. The reverse earns the funding and loses the gap when prices meet.
- A line under the lede reads "Prices as of HH:MM (N min ago)" in the viewer's local time, taken from
  the same timestamp as the top banner. Past 60 minutes it turns the warning colour and adds
  " — these gaps may have closed". It refreshes with the banner and hides with the table.
- Columns:
  - Coin
  - Gap, second, so it stays visible at phone width
  - Buy on (venue, price)
  - Sell on (venue, price)
  - Funding per hour (buy venue / sell venue)
  - Net per hour
  - Hours until funding eats the gap
  - Flags
- The table scrolls inside its own container at phone width, which is the existing `.scroll` pattern.
- Empty state: "No gaps over 0.5% in the latest scan."
- The existing table relabels its leg columns as Buy on / Sell on.

### Publishing

- Publish `out/artifact.html` to the existing Funding Carry Desk artifact,
  https://claude.ai/artifact/Ck7zJM7FtLZ7u2wdFEcqZD, and keep the same title and icon.
  - `out/artifact.html` is the page without its own document head, because the claude.ai viewer
    supplies one.
  - `out/dashboard.html` stays a standalone page for local viewing.
- **Split `refresh_check.sh` (my call).**
  - Today the script writes `out/.last_published` as soon as it regenerates the page. A failed publish
    then reads UNCHANGED for the next hour.
  - After the split, the script regenerates the page and prints CHANGED, UNCHANGED or GENFAIL, but no
    longer writes the state file.
  - A new `./refresh_check.sh --mark-published` writes the state file only after a successful publish.
- **Scheduled task (my call on details).**
  - It runs hourly in the Claude app on this Mac, with working directory `~/Experiments/funding_arb`,
    on Haiku.
  - Each run:
    1. Run `./refresh_check.sh`.
    2. On `CHANGED`, read the live artifact and `out/artifact.html`, republish to the URL, then run
       `--mark-published`.
    3. On `UNCHANGED`, stop.
    4. On `GENFAIL` or a failed publish, say so in the run's report.
  - If Haiku cannot complete the read-then-publish on a test run, the task moves to Sonnet.
  - It is created last, after the finished page is published, so an hourly run never publishes a
    half-built page.
  - Failures show in the task's run history. The page's age stamp shows when it is stale.
- **Branch end state.** `price-gaps` stays checked out while building, so the 30-minute collector starts
  recording bid/ask. When everything is published, the user decides whether to merge it into `main`.

## Acceptance

- Offline tests cover:
  - adapter parsing of bid/ask, including stale Variational quotes and bid > ask
  - the new record fields
  - gap maths in both orientations, multiplier normalisation, mark fallback and the 0.5% threshold
  - the sign of net funding and hours to eat the gap
  - the interval-change flag
  - the panel's empty state
- A test fixture holds the 22 Nov ACE rows copied from `snapshots/2026-11.jsonl`. It covers the runs
  at 19:03, 19:33 and 20:54 UTC (ts 1795374181, 1795375983 and 1795380851). No run selector is added
  to the CLI (my call). Tests on it check:
  - **19:33:** ACE is buy Hyperliquid, sell Variational, gap ≈ 11%, flagged as mark prices, with
    "no funding cost now".
  - **20:54:** gap ≈ 10%, net −1.5%/h, about 6–7 h until funding eats the gap, and Variational flagged
    "now every 1h (was 4h)".
- The 30-minute collector keeps writing runs on the branch, and the existing sections render as before.

## Left to the builder

- Exact layout and styling within the template's tokens.
- How tests are organised.
- Whether also to show each venue's index price or premium.

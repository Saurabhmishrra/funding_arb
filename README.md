# funding_arb

Read-only funding scanner for Hyperliquid, Lighter, Variational and RISEx.
Produces **indicative candidates**, not execution-verified trades. It places no orders.

    python3 -m funding_arb.cli
    python3 -m funding_arb.cli --hold-days 3 --min-oi 500000
    python3 -m funding_arb.cli --json --no-snapshot > rows.json
    python3 make_dashboard.py

`net_apr = gross_apr - round_trip_cost * 365 / hold_days` assumes current
funding rates persist throughout the requested hold. It is annualized, not the
return earned during that hold. `estimated_hold_return` is the corresponding
fraction of one leg's notional. Return on unlevered two-leg capital is roughly half.
Neither estimate includes all execution costs or price-basis P&L.

The cost estimate includes fallback taker fees (Hyperliquid 4.5 bps, RISEx 3 bps),
Lighter's market fee when available (fallback assumes a Standard account), and
half Variational's full base bid/ask spread per crossing. It excludes order-book
spreads, depth/size impact, Variational hedging costs, account-specific fee tiers,
transfers and financing. Confirm actual quotes and account fees before trading.

Funding quotation basis and payment interval are stored separately. Hyperliquid
and RISEx quote hourly fractions; Lighter's comparison feed is normalized to 8h
but pays hourly. Variational's field is treated as an annualized fraction, with
its per-market payment interval retained. These API interpretations need ongoing
verification; conversion consistency alone cannot prove native field semantics.

Variational OI is already USDC: long + short taker OI is the one-sided economic
amount. Its platform-wide total additionally counts the OLP counterparty. Other
adapters convert token OI to USD using mark price. OI is not executable depth.

Tags: `MIRRORED` means approximately equal observed rates, not a structural peg;
`ZERO_LEG` identifies a zero rate needing review; `TIMING` indicates breakeven
before the next payment estimate; `SUSPECT` means spread above 500% APR and is
rejected; `THIN` means insufficient OI. Holds shorter than the estimated time to
both next payments are rejected. Timing remains an approximation, not cashflow simulation.

Calibration rejects inconsistent native-rate/APR conversions. Cross-market
ratios, the Hyperliquid mirror and Binance BTC level are diagnostic warnings,
not proof of unit errors. Skipped checks and warnings are displayed explicitly.

Snapshots use schema version 2 and preserve both rate basis and receipt/cache
age. `snapshots/latest-run.json` records failures and empty runs. The dashboard
excludes old calculation versions from persistence, hides superseded or stale
candidates, and expires displayed data after 120 seconds. It is a static HTML
page: collecting data and rebuilding/reloading the page are separate steps.
Existing historical snapshots remain intact. A failed scan still requires a
renderer refresh to show its failure; already-open pages only expire by age.

    python3 -m pytest                  # offline fixtures and regressions
    python3 -m pytest -m live          # public API integration checks

Exit codes: `0` completed (possibly degraded or zero pairs); `2` invalid arguments
or no usable venue; `3` conversion calibration failure. No signal rows are emitted
on code 3, but a run-status file records the failure unless `--no-snapshot` is set.

See [the audit](docs/AUDIT-2026-09-14.md) for findings, evidence and recommended next work.

## Live local view

    python3 serve_live.py                 # http://127.0.0.1:8787, rescans every 60s
    python3 serve_live.py --interval 30   # faster; 15s is the floor (venue rate limits)

Rescans all four venues on a timer and reloads the page when the data changes.
Scans are held in memory and never written to `snapshots/` — at a 60s cadence that
would be roughly half a gigabyte a day. The hourly collector remains the sole owner
of persisted history, which is what the persistence panel reads.

The published page and the live view render from the same template but treat
staleness differently: a live view that stops updating hides its candidates after
120 seconds, because there is a fault; a published snapshot is expected to be
minutes old and is stamped with its age instead.

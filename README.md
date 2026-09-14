# funding_arb

Cross-venue funding rate scanner for Hyperliquid, Lighter, Variational and RISEx.
Extracts funding rates, normalizes them to annualized APR, and ranks cross-venue
spreads net of round-trip cost. Read-only — it places no orders.

## Usage

    python3 -m funding_arb.cli
    python3 -m funding_arb.cli --hold-days 3 --min-oi 500000
    python3 -m funding_arb.cli --json > rows.json

## Tests

    python3 -m pytest                  # offline, uses recorded fixtures
    python3 -m pytest -m live          # hits the real venue APIs

## Exit codes

| code | meaning |
|------|---------|
| 0 | ran to completion |
| 2 | bad arguments, or no venue returned usable data |
| 3 | calibration failed — the unit constants could not be verified, so **no signals were emitted** |

## Reading the output

`NET%` is per unit of **one leg's** notional. Unlevered you post margin on both
venues, so return on deployed capital is roughly half the figure shown.

Tags: `MIRRORED` venues structurally pegged · `ZERO_LEG` one leg exactly zero,
possibly uninitialized · `TIMING` breakeven shorter than the slow leg's settlement
interval · `SUSPECT` spread above 500% APR · `THIN` a leg below the OI floor.

Every run prints its calibration status first. A check that was SKIPPED is not a
check that passed: `calibration: ok` with skipped checks means nothing contradicted
the unit constants, not that they were verified.

Known limitation: the cost model assumes fills at the touch. The OI floor is a
liquidity proxy, not a depth model, so the widest spreads are the least trustworthy.

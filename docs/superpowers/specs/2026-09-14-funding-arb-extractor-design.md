# Cross-Venue Funding Rate Arbitrage Extractor

**Date:** 2026-09-14
**Status:** Approved design, ready for implementation planning
**Scope:** Extract and rank. No order placement. Execution is explicitly deferred.

## Problem

Four perp venues — Hyperliquid, Lighter, Variational, RISEx — publish funding rates in
mutually incompatible units, under mutually incompatible symbol conventions, with
heterogeneous cost structures. The goal is a tool that reads all four, normalizes to a
single comparable number, and ranks cross-venue funding spreads **net of realistic
round-trip cost**, so the operator can decide whether a trade is worth placing manually.

The hard part is not fetching. It is refusing to emit opportunities that are artifacts of
unit errors, symbol mismatches, stale quotes, or settlement-timing assumptions.

## Verified facts

All four endpoints are public and unauthenticated. Every value below was confirmed live
on 2026-09-14, not read from documentation.

| Venue | Endpoint | Funding field | Native unit |
|---|---|---|---|
| Hyperliquid | `POST https://api.hyperliquid.xyz/info` body `{"type":"metaAndAssetCtxs"}` | `funding` | per 1h |
| Lighter | `GET https://mainnet.zklighter.elliot.ai/api/v1/funding-rates` (rows `exchange=="lighter"`) | `rate` | per 8h |
| Variational | `GET https://omni-client-api.prod.ap-northeast-1.variational.io/metadata/stats` | `funding_rate` | **already annualized** |
| RISEx | `GET https://api.rise.trade/v1/markets` | `current_funding_rate` | per 1h |

Supporting endpoints: Lighter `GET /api/v1/orderBookDetails` for mark price, open
interest and fees; RISEx also returns `funding_rate_8h` alongside the hourly rate.

### Variational's unit is the primary trap

Variational's docs describe `funding_rate` as a decimal alongside a
`funding_interval_s` of 28800, which reads as "decimal per 8h". That reading is wrong
by a factor of 1095. Tested against Hyperliquid across 86 shared symbols:

| Hypothesis | Median ratio to HL APR |
|---|---|
| already annualized | **1.0000** |
| decimal per interval | 1095.0000 |
| percent per interval | 10.9500 |

`funding_interval_s` is informational only. Treating it as a conversion factor produces
five-figure fake APRs on every Variational pair.

Independent corroboration of the other two constants: Lighter's funding-rates endpoint
also carries Binance, Bybit and Hyperliquid rows in the same 8h unit. Lighter-as-8h
against HL-as-1h gives a median ratio of 0.96, Binance-as-8h gives 0.91, and Binance's
raw BTC rate reads `9.005e-05` — the textbook 0.01%/8h floor. Two independent sources
agree, so both unit constants are pinned.

### Fees

| Venue | Taker | Maker | Source |
|---|---|---|---|
| Lighter | **0.000%** | 0.000% | live API (`taker_fee`, `maker_fee`) |
| RISEx | 0.030% | 0.010% | docs |
| Hyperliquid | 0.045% base | 0.015% | docs, tiered on rolling 14d volume |
| Variational | no explicit fee | — | cost is the quoted spread, live per-symbol `base_spread_bps` |

Lighter being genuinely zero-fee means any pair including it has a very low round trip
and therefore a very short breakeven hold.

### Observed market structure

Venue coverage: Hyperliquid 234 markets, Lighter 217, Variational 553, RISEx 30 active.

| Pair | Shared symbols | Median spread | Max spread |
|---|---|---|---|
| HL / Lighter | 96 | 0.4% APR | 262% |
| HL / Variational | 170 | 1.4% | 197% |
| HL / RISEx | 15 | 6.6% | 102% |
| Lighter / Variational | 156 | 3.5% | 171% |
| Lighter / RISEx | 28 | 4.7% | 171% |
| Variational / RISEx | 26 | 6.2% | 117% |

Medians are small; tails are large. The tails are also where stale quotes on illiquid
names manufacture fake spreads, so tail handling is the core correctness problem.

**Variational mirrors Hyperliquid exactly on 82 of 170 shared symbols** (identical to
<1e-6 APR). On that half the pair is structurally pegged and can never produce a spread.
This must be reported, not silently rendered as a zero row.

## Architecture

Approach: venue adapters behind a uniform interface, feeding a shared core. Each venue's
quirks stay sealed in one small file, and a later executor grows a `place_order()` on the
same adapter without disturbing the ranking logic.

```
funding_arb/
├── venues/
│   ├── base.py          FundingQuote, VenueAdapter protocol
│   ├── hyperliquid.py
│   ├── lighter.py
│   ├── variational.py
│   └── risex.py
├── normalize.py         unit conversion, symbol canonicalization, asset classification
├── calibrate.py         the unit guard
├── pairs.py             spread enumeration, mirror detection
├── costs.py             per-venue leg cost
├── rank.py              net APR, breakeven, tags, gates
├── store.py             JSONL snapshot append
└── cli.py               table + JSON output
```

Dependencies: stdlib only (`urllib.request`, `json`, `dataclasses`), matching the
`quant_btc` convention in this workspace. No `requests`, which is not installed.

## Data model

```python
@dataclass(frozen=True)
class FundingQuote:
    venue: str                       # hyperliquid | lighter | variational | risex
    base: str                        # canonical asset, e.g. "PEPE" — the join key
    venue_symbol: str                # as spelled there: "kPEPE" / "1000PEPE" / "BTC/USDC"
    multiplier: int                  # 1 | 1_000 | 1_000_000 — sizing only, never rate math
    asset_class: str                 # crypto | rwa | unknown
    apr: float                       # SIGNED annualized decimal
    native_rate: float               # untouched from API, for audit
    native_interval_s: int           # untouched from API, for audit
    mark_price: float
    open_interest_usd: float | None
    next_funding_time_ms: int | None
    quoted_spread_bps: float | None  # Variational only
    fetched_at: float                # epoch seconds
```

`apr` is the only field downstream code reads for rate math. `native_rate` and
`native_interval_s` are retained so any row can be reconstructed and audited.

**Sign convention, defined once:** positive APR means longs pay shorts. To earn a spread,
**short the higher-APR venue and long the lower-APR venue**. A flipped sign inverts every
recommendation the tool makes, so it gets a dedicated test.

### Unit conversion

| Venue | Conversion | Self-check |
|---|---|---|
| Hyperliquid | `apr = funding * 8760` | — |
| Lighter | `apr = rate * 1095` | — |
| Variational | `apr = funding_rate` | assert `funding_interval_s` unused |
| RISEx | `apr = current_funding_rate * 8760` | `current*8760 ≈ funding_rate_8h*1095` |

RISEx ships both fields, so it validates itself for free; divergence means their API
changed.

### Symbol canonicalization

The join key is the base asset with the multiplier parsed out and carried separately.
Funding rate is a percentage of notional, so `kPEPE` at +10% and `1000PEPE` at +5% is a
valid 5% comparison — the multiplier never enters rate math. It is emitted as metadata
for sizing the two legs.

Confirmed live mismatches:

- Hyperliquid uses a `k` prefix for 1000x contracts: `kPEPE, kSHIB, kBONK, kLUNC,
  kFLOKI, kDOGS, kNEIRO`
- Lighter uses a `1000` prefix: `1000PEPE, 1000SHIB, 1000BONK, 1000FLOKI, 1000NOT`
- Variational adds `1000000MOG`, a 1,000,000x contract
- RISEx uses pair notation: `BTC/USDC`

A naive string join matches **none** of the meme-coin contracts — precisely the names
where funding dislocates hardest.

```
kPEPE       -> ("PEPE", 1_000)
1000PEPE    -> ("PEPE", 1_000)
1000000MOG  -> ("MOG", 1_000_000)
BTC/USDC    -> ("BTC", 1)
```

Hyperliquid rows with `isDelisted` set are dropped (56 markets, including MATIC, RNDR,
FTM, MKR).

### Asset classification

Derived, never hardcoded, and **fails closed**. A hardcoded ticker list was tested and
leaked SNDK (SanDisk), NBIS (Nebius), CRCL and VVV straight into the top of the ranking.
RWA perps deserve exclusion by default because they cannot be cleanly arbed against spot
and they gap across market closures — which is exactly why their apparent spreads are the
largest.

1. Variational's `name` field, corporate-suffix regex
   (`Corporation|Inc|N\.V\.|Ltd|PLC|AG|SA|Holdings|Group`). Widest coverage at 553
   symbols, so it is the classifier of record. `"Sandisk Corporation"` -> `rwa`,
   `"Bitcoin"` -> `crypto`
2. Curated deny-list for index and commodity names: `SPX, NATGAS, GOLD, OIL`
3. Anything unclassified -> `unknown`, excluded by default, available behind
   `--include-rwa`

## Calibration guard

Runs before any row is emitted. Its purpose is catching order-of-magnitude unit drift,
not disagreement — venues genuinely differ, which is the entire product.

1. Hyperliquid's own API (`*8760`) against Lighter's mirror of Hyperliquid (`*1095`) must
   agree: median ratio across shared symbols in `[0.75, 1.33]`. These are two independent
   sources for one quantity, so the band is far tighter than the cross-venue band below.
   Measured 2026-09-14: 0.96.
2. Binance BTC from Lighter's payload must land near `1e-4` per 8h — an absolute anchor.
3. For each venue, the **median** ratio of its APR to the reference across all shared
   symbols must fall in `[0.25, 4.0]`.

The band is deliberately loose. Real dispersion is wide, but the wrong Variational
reading is off by 1095x and the percent reading by 10.95x — both far outside — while
today's real medians sit at 1.00, 0.96 and 0.91. Median across many symbols is robust to
individual outliers.

**On breach the run aborts and prints the diagnostic table.** Emitting no signal is
strictly better than emitting a 100,000% APR phantom.

## Economics

```
leg_cost(v)  = taker_fee[v]                     fee venues
             = quoted_spread_bps / 1e4          Variational, per-symbol, live
rt_cost      = (leg_cost(A) + leg_cost(B)) * 2  both legs, in and out
gross_apr    = abs(apr_A - apr_B)
net_apr(H)   = gross_apr - 365 * rt_cost / H
breakeven_H  = 365 * rt_cost / gross_apr
```

Round trips by pair: Lighter/Variational ~2.2 bps, Lighter/RISEx 6 bps, Lighter/HL 9 bps,
HL/RISEx 15 bps.

`net_apr` is quoted **per unit of one leg's notional**, and the output labels it as such.
Unlevered, margin is posted on both venues, so return on deployed capital is roughly half
the quoted figure.

### Settlement-timing correction

Hyperliquid and RISEx pay hourly. Lighter and Variational settle on 8-hour boundaries and
pay only to positions held at the snapshot. Cheap pairs produce breakeven holds as short
as 0.15 days (3.6 hours), which is shorter than one settlement period on the slow leg —
so the naive breakeven is unreachable.

```
min_hold_to_collect = max over legs (time until that leg's next settlement)
```

Rows where `breakeven_H < min_hold_to_collect` are tagged `TIMING`: the edge is real only
if the position is held past the slower leg's snapshot.

## Output

Rows are tagged rather than silently dropped, so nothing disappears without a reason.

| Tag | Meaning |
|---|---|
| `MIRRORED` | legs identical to <1e-6 — structural peg, not an opportunity. Gross spread is 0 by construction, so these fail the `net_apr > 0` gate and never rank; the tag exists so the JSON explains *why* a symbol you expected is absent |
| `ZERO_LEG` | one leg exactly 0.0 — possibly uninitialized, not free money |
| `TIMING` | breakeven shorter than the slow leg's settlement interval |
| `SUSPECT` | gross spread > 500% APR — treated as a stale quote until proven otherwise |
| `THIN` | either leg below the open-interest floor |

Gates, all configurable: `min_oi_usd` on both legs (default $250,000),
`asset_class == crypto`, data freshness, and `net_apr > 0` at the default 7-day hold.
Against live data, 177 pairs clear the OI gate and 76 are net-positive at 7 days.

Surfaces:
- Ranked CLI table, sorted by net APR at the configured hold, with breakeven days
- `--json` emitting the complete row set including rejected rows and their reasons.
  This is the seam a later executor reads.

### Snapshot persistence

Every run appends one line per row to `snapshots/YYYY-MM.jsonl`. Write only — no analysis
layer in this scope. The rationale is that a point-in-time snapshot cannot distinguish a
spread that has held for six hours from one that has existed for six seconds, and prior
work in this workspace found funding-rate signals decaying badly out of sample
(IC 0.358 -> 0.039). The append costs no extra API calls and makes persistence
measurable later.

Line schema: the full `FundingQuote` pair plus computed `gross_apr`, `rt_cost`,
`net_apr`, `breakeven_H`, tags, and `run_id`.

## Error handling

- **Per-venue isolation.** One venue failing degrades to the remaining venues rather than
  crashing. The output names which venues are missing, and pairs involving them are absent
  rather than silently zero.
- **Retries**: up to 3 attempts on transport errors with exponential backoff (1s, 2s, 4s);
  per-request timeout of 30s.
- **Rate limits.** Variational allows 10 requests per 10s per IP; the design issues one
  request per venue per run, well inside every limit.
- **Absent fields.** Confirmed real: `base_spread_bps` is missing on some Variational
  listings. Every optional field has a documented fallback, and Variational's spread falls
  back to a conservative 5.0 bps rather than to zero — a missing cost must never read as
  free.
- **Calibration breach** is a hard abort, not a warning.
- **Staleness.** A venue whose payload is older than `max_age_s` (default 120) at ranking
  time is excluded, and the output names it as excluded rather than omitting it silently.

## Testing

Recorded fixtures captured from each live endpoint, so tests run offline and
deterministically.

- Unit conversion per venue against fixtures, asserting known APR values
- **Sign convention**: constructed case where A > B asserts short-leg == A
- **Multiplier aliasing**: `kPEPE` and `1000PEPE` join to base `PEPE` with correct
  multipliers preserved
- **Calibration guard**: a deliberately 1095x-wrong Variational fixture must abort
- **Economics**: known spread and known cost produce a hand-computed breakeven
- **Asset classification**: `"Sandisk Corporation"` -> `rwa`, `"Bitcoin"` -> `crypto`,
  unclassified -> `unknown` and excluded
- **Missing-field fallback**: a Variational listing without `base_spread_bps` yields the
  conservative default, not zero
- **Degradation**: one adapter raising still produces ranked output from the rest
- Live smoke test asserting all four adapters return plausible counts and the guard passes

## Out of scope

Order placement, signing, and position management. Three of the four venues require
EIP-712 permit signing — RISEx in particular needs byte-packed order payloads and
nonce-bitmap management. The adapter boundary and the JSON output are designed as the
seam for that later work, but none of it is built here.

Also out of scope: spread persistence analysis, position sizing, margin modelling, and
depth-aware slippage. The cost model assumes fills at the touch; the open-interest gate is
a liquidity proxy, not a depth model. This is stated as a known limitation rather than
silently assumed away.

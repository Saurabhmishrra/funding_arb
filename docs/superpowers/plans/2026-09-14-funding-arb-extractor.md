# Funding Arb Extractor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Read funding rates from Hyperliquid, Lighter, Variational and RISEx, normalize them to a single comparable annualized number, and rank cross-venue spreads net of round-trip cost.

**Architecture:** Four venue adapters behind a uniform `VenueAdapter` protocol each return `list[FundingQuote]` with a single normalized `apr` field. A shared core canonicalizes symbols, verifies unit constants against independent references, enumerates venue pairs, applies a cost model, and ranks. Output is a CLI table plus JSON; every run appends to a JSONL snapshot log.

**Tech Stack:** Python 3.9.6 (system), stdlib only (`urllib.request`, `json`, `dataclasses`), pytest 8.4.2.

## Global Constraints

- **Python 3.9.6** is the target. `pytest` 8.4.2 is already installed against it. No venv, no third-party runtime dependencies — matching the `quant_btc` convention in this workspace.
- **Every module starts with `from __future__ import annotations`.** This is mandatory: the codebase uses PEP 604 (`float | None`) annotations, which parse on 3.9 only with that import. Verified working.
- **stdlib only.** `requests` is NOT installed and must not be used. HTTP goes through `urllib.request`.
- **Sign convention, project-wide:** positive `apr` means longs pay shorts. To earn a spread, **short the higher-APR venue, long the lower-APR venue**.
- **Unit constants are fixed and must never be recomputed from API metadata:** Hyperliquid `*8760` (1h), Lighter `*1095` (8h), Variational `*1` (already annualized), RISEx `*8760` (1h). Variational's `funding_interval_s` is informational only.
- **Tests read committed fixtures in `tests/fixtures/`, never the network**, except the single live smoke test in Task 12.
- Spec of record: `docs/superpowers/specs/2026-09-14-funding-arb-extractor-design.md`.

---

## File Structure

| File | Responsibility |
|---|---|
| `funding_arb/venues/base.py` | `FundingQuote` dataclass, `VenueAdapter` protocol, `http_json()` with retry/timeout |
| `funding_arb/normalize.py` | Symbol canonicalization, asset classification, class-map propagation |
| `funding_arb/venues/hyperliquid.py` | HL adapter; `*8760`; drops `isDelisted` |
| `funding_arb/venues/lighter.py` | Lighter adapter; `*1095`; merges funding-rates with orderBookDetails |
| `funding_arb/venues/variational.py` | Variational adapter; `*1`; spread-bps fallback; names feed classification |
| `funding_arb/venues/risex.py` | RISEx adapter; `*8760`; dual-field self-check |
| `funding_arb/calibrate.py` | Unit guard; hard-aborts on order-of-magnitude drift |
| `funding_arb/costs.py` | Per-leg cost, round-trip cost |
| `funding_arb/pairs.py` | `SpreadRow`, pair enumeration, mirror detection |
| `funding_arb/rank.py` | Net APR, breakeven, settlement timing, tags, gates |
| `funding_arb/store.py` | JSONL snapshot append |
| `funding_arb/cli.py` | Argument parsing, table rendering, `--json` |

Fixtures already captured at `tests/fixtures/` (5 files, untracked — Task 1 commits them).

---

### Task 1: Foundation — data model, HTTP, fixtures

**Files:**
- Create: `funding_arb/__init__.py`, `funding_arb/venues/__init__.py`
- Create: `funding_arb/venues/base.py`
- Create: `tests/conftest.py`, `tests/test_base.py`
- Create: `pytest.ini`
- Commit: `tests/fixtures/*.json` (already on disk)

**Interfaces:**
- Consumes: nothing
- Produces: `FundingQuote` (frozen dataclass, fields below), `VenueAdapter` protocol with `name: str` and `fetch() -> list[FundingQuote]`, `http_json(url, payload=None, timeout=30, attempts=3, opener=None, sleep=time.sleep) -> Any`

- [ ] **Step 1: Write the failing test**

`tests/conftest.py`:
```python
from __future__ import annotations
import json, pathlib, pytest

FIXTURES = pathlib.Path(__file__).parent / "fixtures"

def _load(name):
    return json.loads((FIXTURES / name).read_text())

@pytest.fixture(scope="session")
def hl_raw(): return _load("hyperliquid_meta.json")

@pytest.fixture(scope="session")
def lighter_funding_raw(): return _load("lighter_funding.json")

@pytest.fixture(scope="session")
def lighter_books_raw(): return _load("lighter_orderbooks.json")

@pytest.fixture(scope="session")
def variational_raw(): return _load("variational_stats.json")

@pytest.fixture(scope="session")
def risex_raw(): return _load("risex_markets.json")
```

`tests/test_base.py`:
```python
from __future__ import annotations
import dataclasses, pytest
from funding_arb.venues.base import FundingQuote, http_json

def _q(**kw):
    base = dict(venue="hyperliquid", base="BTC", venue_symbol="BTC", multiplier=1,
                asset_class="crypto", apr=0.1095, native_rate=0.0000125,
                native_interval_s=3600, mark_price=77300.0, open_interest_usd=1e9,
                next_funding_time_ms=None, quoted_spread_bps=None, fetched_at=0.0)
    base.update(kw)
    return FundingQuote(**base)

def test_funding_quote_is_frozen():
    q = _q()
    with pytest.raises(dataclasses.FrozenInstanceError):
        q.apr = 0.5

def test_http_json_retries_then_succeeds():
    calls = []
    def opener(req, timeout):
        calls.append(1)
        if len(calls) < 3:
            raise OSError("boom")
        class R:
            def read(self): return b'{"ok": true}'
            def __enter__(self): return self
            def __exit__(self, *a): return False
        return R()
    slept = []
    out = http_json("https://x.test", opener=opener, sleep=slept.append)
    assert out == {"ok": True}
    assert len(calls) == 3
    assert slept == [1, 2]

def test_http_json_raises_after_exhausting_attempts():
    def opener(req, timeout): raise OSError("always")
    with pytest.raises(RuntimeError, match="failed after 3 attempts"):
        http_json("https://x.test", opener=opener, sleep=lambda s: None)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd /Users/mishy/Experiments/funding_arb && python3 -m pytest tests/test_base.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'funding_arb'`

- [ ] **Step 3: Write minimal implementation**

`pytest.ini`:
```ini
[pytest]
testpaths = tests
pythonpath = .
```

`funding_arb/__init__.py` and `funding_arb/venues/__init__.py`: empty files.

`funding_arb/venues/base.py`:
```python
from __future__ import annotations

import json
import time
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Protocol

UA = {"User-Agent": "funding-arb/1.0", "Content-Type": "application/json"}


@dataclass(frozen=True)
class FundingQuote:
    venue: str
    base: str
    venue_symbol: str
    multiplier: int
    asset_class: str
    apr: float
    native_rate: float
    native_interval_s: int
    mark_price: float
    open_interest_usd: float | None
    next_funding_time_ms: int | None
    quoted_spread_bps: float | None
    fetched_at: float


class VenueAdapter(Protocol):
    name: str

    def fetch(self) -> list[FundingQuote]: ...


def http_json(
    url: str,
    payload: Any = None,
    timeout: int = 30,
    attempts: int = 3,
    opener: Callable[..., Any] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Any:
    """GET, or POST when payload is given. Retries transport errors with backoff."""
    opener = opener or urllib.request.urlopen
    data = json.dumps(payload).encode() if payload is not None else None
    last: Exception | None = None
    for i in range(attempts):
        try:
            req = urllib.request.Request(url, headers=UA, data=data)
            with opener(req, timeout=timeout) as resp:
                return json.loads(resp.read())
        except Exception as exc:  # transport or decode
            last = exc
            if i < attempts - 1:
                sleep(2 ** i)
    raise RuntimeError(f"{url} failed after {attempts} attempts: {last}")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_base.py -v`
Expected: PASS, 3 passed

- [ ] **Step 5: Commit**

```bash
git add pytest.ini funding_arb tests
git commit -m "feat: FundingQuote data model, HTTP helper with retries, live fixtures"
```

---

### Task 2: Symbol canonicalization and asset classification

**Files:**
- Create: `funding_arb/normalize.py`
- Create: `tests/test_normalize.py`

**Interfaces:**
- Consumes: `FundingQuote` from Task 1
- Produces: `canon_symbol(venue_symbol: str) -> tuple[str, int]`, `classify_from_name(base: str, name: str | None) -> str`, `build_class_map(quotes: list[FundingQuote]) -> dict[str, str]`, `apply_class_map(quotes: list[FundingQuote], cmap: dict[str, str]) -> list[FundingQuote]`

Classification is two-phase because only Variational supplies human-readable names. Adapters that have a name call `classify_from_name`; the rest emit `"unknown"`. After all venues are fetched, `build_class_map` resolves one class per base and `apply_class_map` rewrites every quote so a name known to one venue classifies that asset everywhere.

- [ ] **Step 1: Write the failing test**

`tests/test_normalize.py`:
```python
from __future__ import annotations
import dataclasses
from funding_arb.normalize import (canon_symbol, classify_from_name,
                                   build_class_map, apply_class_map)
from funding_arb.venues.base import FundingQuote

def _q(venue, base, asset_class="unknown"):
    return FundingQuote(venue=venue, base=base, venue_symbol=base, multiplier=1,
                        asset_class=asset_class, apr=0.0, native_rate=0.0,
                        native_interval_s=3600, mark_price=1.0, open_interest_usd=1.0,
                        next_funding_time_ms=None, quoted_spread_bps=None, fetched_at=0.0)

def test_k_prefix_maps_to_thousand_multiplier():
    assert canon_symbol("kPEPE") == ("PEPE", 1000)
    assert canon_symbol("kSHIB") == ("SHIB", 1000)
    assert canon_symbol("kNEIRO") == ("NEIRO", 1000)

def test_numeric_prefix_maps_to_same_base_as_k_prefix():
    assert canon_symbol("1000PEPE") == ("PEPE", 1000)
    assert canon_symbol("kPEPE")[0] == canon_symbol("1000PEPE")[0]

def test_million_multiplier_parsed():
    assert canon_symbol("1000000MOG") == ("MOG", 1_000_000)

def test_pair_notation_stripped():
    assert canon_symbol("BTC/USDC") == ("BTC", 1)

def test_plain_symbol_unchanged():
    assert canon_symbol("BTC") == ("BTC", 1)
    assert canon_symbol("HYPE") == ("HYPE", 1)

def test_lowercase_k_word_not_mistaken_for_multiplier():
    # only the explicit HL alias table counts; a real asset starting with k is safe
    assert canon_symbol("kaito") == ("KAITO", 1)

def test_corporate_name_classifies_as_rwa():
    assert classify_from_name("SNDK", "Sandisk Corporation") == "rwa"
    assert classify_from_name("NBIS", "Nebius Group N.V.") == "rwa"

def test_crypto_name_classifies_as_crypto():
    assert classify_from_name("BTC", "Bitcoin") == "crypto"

def test_denylist_beats_name():
    assert classify_from_name("SPX", "S&P 500 Index") == "rwa"
    assert classify_from_name("NATGAS", "Natural Gas") == "rwa"

def test_missing_name_is_unknown():
    assert classify_from_name("WIF", None) == "unknown"

def test_class_map_propagates_across_venues():
    quotes = [_q("variational", "SNDK", "rwa"), _q("lighter", "SNDK", "unknown")]
    cmap = build_class_map(quotes)
    assert cmap["SNDK"] == "rwa"
    out = apply_class_map(quotes, cmap)
    assert {q.asset_class for q in out} == {"rwa"}

def test_class_map_does_not_downgrade_known_to_unknown():
    quotes = [_q("lighter", "BTC", "unknown"), _q("variational", "BTC", "crypto")]
    cmap = build_class_map(quotes)
    assert cmap["BTC"] == "crypto"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_normalize.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'funding_arb.normalize'`

- [ ] **Step 3: Write minimal implementation**

`funding_arb/normalize.py`:
```python
from __future__ import annotations

import re
from dataclasses import replace

from funding_arb.venues.base import FundingQuote

# Hyperliquid spells 1000x contracts with a k prefix. This table is explicit rather
# than a regex so a genuine asset whose ticker starts with k is never mangled.
K_ALIASES: dict[str, tuple[str, int]] = {
    "kPEPE": ("PEPE", 1000),
    "kSHIB": ("SHIB", 1000),
    "kBONK": ("BONK", 1000),
    "kLUNC": ("LUNC", 1000),
    "kFLOKI": ("FLOKI", 1000),
    "kDOGS": ("DOGS", 1000),
    "kNEIRO": ("NEIRO", 1000),
}

_NUM_PREFIX = re.compile(r"^(1000000|1000)([A-Za-z0-9]+)$")

# Index and commodity names that no corporate-suffix regex will catch.
RWA_DENYLIST = {"SPX", "NATGAS", "GOLD", "OIL"}

_CORP = re.compile(
    r"(?:\b(?:Corporation|Corp|Incorporated|Inc|Ltd|Limited|PLC|AG|Holdings|Group|"
    r"Company|Technologies|Therapeutics|Pharmaceuticals)\b|N\.V\.|S\.A\.)",
    re.IGNORECASE,
)


def canon_symbol(venue_symbol: str) -> tuple[str, int]:
    """Return (canonical base asset, contract multiplier)."""
    s = venue_symbol.strip()
    if s in K_ALIASES:
        return K_ALIASES[s]
    s = s.split("/")[0].split("-")[0]
    m = _NUM_PREFIX.match(s)
    if m:
        return m.group(2).upper(), int(m.group(1))
    return s.upper(), 1


def classify_from_name(base: str, name: str | None) -> str:
    """crypto | rwa | unknown. Fails closed: no name means unknown, not crypto."""
    if base.upper() in RWA_DENYLIST:
        return "rwa"
    if not name:
        return "unknown"
    return "rwa" if _CORP.search(name) else "crypto"


_RANK = {"unknown": 0, "crypto": 1, "rwa": 2}


def build_class_map(quotes: list[FundingQuote]) -> dict[str, str]:
    """One class per base. A definite classification beats 'unknown'; rwa beats crypto."""
    out: dict[str, str] = {}
    for q in quotes:
        cur = out.get(q.base, "unknown")
        if _RANK[q.asset_class] > _RANK[cur]:
            out[q.base] = q.asset_class
    return out


def apply_class_map(quotes: list[FundingQuote], cmap: dict[str, str]) -> list[FundingQuote]:
    return [replace(q, asset_class=cmap.get(q.base, "unknown")) for q in quotes]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_normalize.py -v`
Expected: PASS, 11 passed

- [ ] **Step 5: Commit**

```bash
git add funding_arb/normalize.py tests/test_normalize.py
git commit -m "feat: symbol canonicalization and fail-closed asset classification"
```

---

### Task 3: Hyperliquid adapter

**Files:**
- Create: `funding_arb/venues/hyperliquid.py`
- Create: `tests/test_hyperliquid.py`

**Interfaces:**
- Consumes: `FundingQuote`, `http_json` (Task 1); `canon_symbol` (Task 2)
- Produces: `HyperliquidAdapter` with `name = "hyperliquid"`, `fetch() -> list[FundingQuote]`, and `parse(raw: Any, now: float) -> list[FundingQuote]` for offline testing

Every adapter exposes `parse(raw, now)` separately from `fetch()` so tests exercise parsing against fixtures with no network.

- [ ] **Step 1: Write the failing test**

`tests/test_hyperliquid.py`:
```python
from __future__ import annotations
import pytest
from funding_arb.venues.hyperliquid import HyperliquidAdapter

def test_btc_apr_uses_hourly_constant(hl_raw):
    quotes = HyperliquidAdapter().parse(hl_raw, now=123.0)
    btc = [q for q in quotes if q.base == "BTC"][0]
    assert btc.native_rate == pytest.approx(0.0000125)
    assert btc.native_interval_s == 3600
    assert btc.apr == pytest.approx(0.1095)          # 0.0000125 * 8760
    assert btc.venue == "hyperliquid"
    assert btc.fetched_at == 123.0

def test_delisted_markets_dropped(hl_raw):
    quotes = HyperliquidAdapter().parse(hl_raw, now=0.0)
    bases = {q.base for q in quotes}
    delisted = {a["name"] for a in hl_raw[0]["universe"] if a.get("isDelisted")}
    assert delisted, "fixture should contain delisted markets"
    assert not (bases & {d.upper() for d in delisted})

def test_k_prefixed_symbols_canonicalized(hl_raw):
    quotes = HyperliquidAdapter().parse(hl_raw, now=0.0)
    pepe = [q for q in quotes if q.base == "PEPE"]
    assert pepe, "kPEPE should canonicalize to base PEPE"
    assert pepe[0].multiplier == 1000
    assert pepe[0].venue_symbol == "kPEPE"

def test_open_interest_is_usd_notional(hl_raw):
    quotes = HyperliquidAdapter().parse(hl_raw, now=0.0)
    btc = [q for q in quotes if q.base == "BTC"][0]
    assert btc.open_interest_usd > 1e8   # BTC OI on HL is hundreds of millions USD

def test_asset_class_left_unknown_for_downstream_map(hl_raw):
    quotes = HyperliquidAdapter().parse(hl_raw, now=0.0)
    assert all(q.asset_class == "unknown" for q in quotes)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_hyperliquid.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'funding_arb.venues.hyperliquid'`

- [ ] **Step 3: Write minimal implementation**

`funding_arb/venues/hyperliquid.py`:
```python
from __future__ import annotations

import time
from typing import Any

from funding_arb.normalize import canon_symbol
from funding_arb.venues.base import FundingQuote, http_json

URL = "https://api.hyperliquid.xyz/info"
HOURLY_TO_APR = 24 * 365  # 8760


class HyperliquidAdapter:
    name = "hyperliquid"

    def fetch(self) -> list[FundingQuote]:
        raw = http_json(URL, payload={"type": "metaAndAssetCtxs"})
        return self.parse(raw, now=time.time())

    def parse(self, raw: Any, now: float) -> list[FundingQuote]:
        universe, ctxs = raw[0]["universe"], raw[1]
        out: list[FundingQuote] = []
        for asset, ctx in zip(universe, ctxs):
            if asset.get("isDelisted"):
                continue
            base, mult = canon_symbol(asset["name"])
            mark = float(ctx["markPx"])
            out.append(
                FundingQuote(
                    venue=self.name,
                    base=base,
                    venue_symbol=asset["name"],
                    multiplier=mult,
                    asset_class="unknown",
                    apr=float(ctx["funding"]) * HOURLY_TO_APR,
                    native_rate=float(ctx["funding"]),
                    native_interval_s=3600,
                    mark_price=mark,
                    open_interest_usd=float(ctx["openInterest"]) * mark,
                    next_funding_time_ms=None,
                    quoted_spread_bps=None,
                    fetched_at=now,
                )
            )
        return out
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_hyperliquid.py -v`
Expected: PASS, 5 passed

- [ ] **Step 5: Commit**

```bash
git add funding_arb/venues/hyperliquid.py tests/test_hyperliquid.py
git commit -m "feat: Hyperliquid adapter with 8760 hourly constant"
```

---

### Task 4: Lighter adapter

**Files:**
- Create: `funding_arb/venues/lighter.py`
- Create: `tests/test_lighter.py`

**Interfaces:**
- Consumes: `FundingQuote`, `http_json`, `canon_symbol`
- Produces: `LighterAdapter` with `name = "lighter"`, `fetch()`, and `parse(funding_raw, books_raw, now) -> list[FundingQuote]`; also `reference_rates(funding_raw) -> dict[str, dict[str, float]]` returning `{exchange: {base: apr_8h_converted}}` for the calibration guard in Task 7.

Lighter needs two endpoints: `/funding-rates` carries the rates (including other exchanges' rates, which Task 7 uses as references) and `/orderBookDetails` carries mark price and open interest. Only rows with `exchange == "lighter"` become Lighter quotes.

- [ ] **Step 1: Write the failing test**

`tests/test_lighter.py`:
```python
from __future__ import annotations
import pytest
from funding_arb.venues.lighter import LighterAdapter, EIGHT_HOUR_TO_APR

def test_eth_apr_uses_eight_hour_constant(lighter_funding_raw, lighter_books_raw):
    quotes = LighterAdapter().parse(lighter_funding_raw, lighter_books_raw, now=0.0)
    eth = [q for q in quotes if q.base == "ETH"][0]
    assert eth.native_rate == pytest.approx(9.6e-05)
    assert eth.native_interval_s == 28800
    assert eth.apr == pytest.approx(9.6e-05 * 1095)   # ~0.10512
    assert EIGHT_HOUR_TO_APR == 1095

def test_only_lighter_rows_become_quotes(lighter_funding_raw, lighter_books_raw):
    quotes = LighterAdapter().parse(lighter_funding_raw, lighter_books_raw, now=0.0)
    assert all(q.venue == "lighter" for q in quotes)
    # fixture contains binance/bybit/hyperliquid rows that must not leak in
    exchanges = {r["exchange"] for r in lighter_funding_raw["funding_rates"]}
    assert {"binance", "bybit", "hyperliquid"} <= exchanges
    assert len(quotes) < len(lighter_funding_raw["funding_rates"])

def test_reference_rates_expose_other_exchanges(lighter_funding_raw):
    refs = LighterAdapter().reference_rates(lighter_funding_raw)
    assert "hyperliquid" in refs and "binance" in refs
    # Binance BTC 8h rate sits at the classic 0.01%/8h floor
    assert refs["binance"]["BTC"] == pytest.approx(9.134e-05 * 1095, rel=1e-6)

def test_mark_and_oi_joined_from_orderbooks(lighter_funding_raw, lighter_books_raw):
    quotes = LighterAdapter().parse(lighter_funding_raw, lighter_books_raw, now=0.0)
    btc = [q for q in quotes if q.base == "BTC"][0]
    assert btc.mark_price > 1000
    assert btc.open_interest_usd > 1e6

def test_symbol_missing_from_orderbooks_is_skipped(lighter_funding_raw):
    empty_books = {"order_book_details": []}
    quotes = LighterAdapter().parse(lighter_funding_raw, empty_books, now=0.0)
    assert quotes == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_lighter.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'funding_arb.venues.lighter'`

- [ ] **Step 3: Write minimal implementation**

`funding_arb/venues/lighter.py`:
```python
from __future__ import annotations

import time
from collections import defaultdict
from typing import Any

from funding_arb.normalize import canon_symbol
from funding_arb.venues.base import FundingQuote, http_json

FUNDING_URL = "https://mainnet.zklighter.elliot.ai/api/v1/funding-rates"
BOOKS_URL = "https://mainnet.zklighter.elliot.ai/api/v1/orderBookDetails"
EIGHT_HOUR_TO_APR = 3 * 365  # 1095


class LighterAdapter:
    name = "lighter"

    def fetch(self) -> list[FundingQuote]:
        funding = http_json(FUNDING_URL)
        books = http_json(BOOKS_URL)
        return self.parse(funding, books, now=time.time())

    def parse(self, funding_raw: Any, books_raw: Any, now: float) -> list[FundingQuote]:
        books = {b["symbol"]: b for b in books_raw.get("order_book_details", [])}
        out: list[FundingQuote] = []
        for row in funding_raw.get("funding_rates", []):
            if row.get("exchange") != "lighter":
                continue
            book = books.get(row["symbol"])
            if book is None:
                continue  # no mark price means no usable notional
            base, mult = canon_symbol(row["symbol"])
            mark = float(book.get("mark_price") or 0.0)
            oi = float(book.get("open_interest") or 0.0) * mark
            out.append(
                FundingQuote(
                    venue=self.name,
                    base=base,
                    venue_symbol=row["symbol"],
                    multiplier=mult,
                    asset_class="unknown",
                    apr=float(row["rate"]) * EIGHT_HOUR_TO_APR,
                    native_rate=float(row["rate"]),
                    native_interval_s=28800,
                    mark_price=mark,
                    open_interest_usd=oi,
                    next_funding_time_ms=None,
                    quoted_spread_bps=None,
                    fetched_at=now,
                )
            )
        return out

    def reference_rates(self, funding_raw: Any) -> dict[str, dict[str, float]]:
        """{exchange: {base: apr}} for every non-Lighter exchange in the payload.

        These are independent second opinions used by the calibration guard.
        """
        refs: dict[str, dict[str, float]] = defaultdict(dict)
        for row in funding_raw.get("funding_rates", []):
            ex = row.get("exchange")
            if ex == "lighter":
                continue
            base, _ = canon_symbol(row["symbol"])
            refs[ex][base] = float(row["rate"]) * EIGHT_HOUR_TO_APR
        return dict(refs)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_lighter.py -v`
Expected: PASS, 5 passed

- [ ] **Step 5: Commit**

```bash
git add funding_arb/venues/lighter.py tests/test_lighter.py
git commit -m "feat: Lighter adapter with 1095 8h constant and reference-rate extraction"
```

---

### Task 5: Variational adapter

**Files:**
- Create: `funding_arb/venues/variational.py`
- Create: `tests/test_variational.py`

**Interfaces:**
- Consumes: `FundingQuote`, `http_json`, `canon_symbol`, `classify_from_name`
- Produces: `VariationalAdapter` with `name = "variational"`, `fetch()`, `parse(raw, now)`, module constant `FALLBACK_SPREAD_BPS = 5.0`

Two things are load-bearing here. `funding_rate` is **already annualized** and must be used as-is. And `base_spread_bps` is genuinely absent on some listings — it falls back to a conservative 5.0 bps, never to zero, because a missing cost that reads as free manufactures fake edge.

- [ ] **Step 1: Write the failing test**

`tests/test_variational.py`:
```python
from __future__ import annotations
import pytest
from funding_arb.venues.variational import VariationalAdapter, FALLBACK_SPREAD_BPS

def test_funding_rate_is_used_annualized_not_scaled(variational_raw):
    quotes = VariationalAdapter().parse(variational_raw, now=0.0)
    btc = [q for q in quotes if q.base == "BTC"][0]
    assert btc.native_rate == pytest.approx(0.099809)
    assert btc.native_interval_s == 28800
    # the whole point: NOT multiplied by 1095, NOT divided by 100
    assert btc.apr == pytest.approx(0.099809)

def test_interval_is_not_applied_as_conversion(variational_raw):
    quotes = VariationalAdapter().parse(variational_raw, now=0.0)
    btc = [q for q in quotes if q.base == "BTC"][0]
    assert abs(btc.apr) < 1.0, "annualized BTC funding must not be a 100x+ number"

def test_corporate_names_classified_rwa(variational_raw):
    quotes = VariationalAdapter().parse(variational_raw, now=0.0)
    sndk = [q for q in quotes if q.base == "SNDK"]
    assert sndk and sndk[0].asset_class == "rwa"
    btc = [q for q in quotes if q.base == "BTC"][0]
    assert btc.asset_class == "crypto"

def test_missing_spread_falls_back_conservatively():
    raw = {"listings": [{"ticker": "FOO", "name": "Foo", "mark_price": "10",
                         "funding_rate": "0.05", "funding_interval_s": 28800,
                         "open_interest": {"long_open_interest": "100",
                                           "short_open_interest": "100"}}]}
    q = VariationalAdapter().parse(raw, now=0.0)[0]
    assert q.quoted_spread_bps == FALLBACK_SPREAD_BPS
    assert FALLBACK_SPREAD_BPS > 0, "a missing cost must never read as free"

def test_open_interest_averages_long_and_short(variational_raw):
    quotes = VariationalAdapter().parse(variational_raw, now=0.0)
    btc = [q for q in quotes if q.base == "BTC"][0]
    listing = [L for L in variational_raw["listings"] if L["ticker"] == "BTC"][0]
    expected = ((float(listing["open_interest"]["long_open_interest"])
                 + float(listing["open_interest"]["short_open_interest"])) / 2
                * float(listing["mark_price"]))
    assert btc.open_interest_usd == pytest.approx(expected)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_variational.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'funding_arb.venues.variational'`

- [ ] **Step 3: Write minimal implementation**

`funding_arb/venues/variational.py`:
```python
from __future__ import annotations

import time
from typing import Any

from funding_arb.normalize import canon_symbol, classify_from_name
from funding_arb.venues.base import FundingQuote, http_json

URL = "https://omni-client-api.prod.ap-northeast-1.variational.io/metadata/stats"

# base_spread_bps is absent on some listings. Falling back to zero would present a
# real cost as free, so the fallback is deliberately pessimistic.
FALLBACK_SPREAD_BPS = 5.0


class VariationalAdapter:
    name = "variational"

    def fetch(self) -> list[FundingQuote]:
        return self.parse(http_json(URL), now=time.time())

    def parse(self, raw: Any, now: float) -> list[FundingQuote]:
        out: list[FundingQuote] = []
        for listing in raw.get("listings", []):
            base, mult = canon_symbol(listing["ticker"])
            mark = float(listing["mark_price"])
            oi_raw = listing.get("open_interest") or {}
            long_oi = float(oi_raw.get("long_open_interest") or 0.0)
            short_oi = float(oi_raw.get("short_open_interest") or 0.0)
            spread = listing.get("base_spread_bps")
            out.append(
                FundingQuote(
                    venue=self.name,
                    base=base,
                    venue_symbol=listing["ticker"],
                    multiplier=mult,
                    asset_class=classify_from_name(base, listing.get("name")),
                    # ALREADY ANNUALIZED. funding_interval_s is informational only.
                    apr=float(listing["funding_rate"]),
                    native_rate=float(listing["funding_rate"]),
                    native_interval_s=int(listing.get("funding_interval_s") or 28800),
                    mark_price=mark,
                    open_interest_usd=(long_oi + short_oi) / 2 * mark,
                    next_funding_time_ms=None,
                    quoted_spread_bps=(float(spread) if spread is not None
                                       else FALLBACK_SPREAD_BPS),
                    fetched_at=now,
                )
            )
        return out
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_variational.py -v`
Expected: PASS, 5 passed

- [ ] **Step 5: Commit**

```bash
git add funding_arb/venues/variational.py tests/test_variational.py
git commit -m "feat: Variational adapter treating funding_rate as annualized"
```

---

### Task 6: RISEx adapter

**Files:**
- Create: `funding_arb/venues/risex.py`
- Create: `tests/test_risex.py`

**Interfaces:**
- Consumes: `FundingQuote`, `http_json`, `canon_symbol`
- Produces: `RisexAdapter` with `name = "risex"`, `fetch()`, `parse(raw, now)`, `selfcheck_ratio(market: dict) -> float`

RISEx returns both `current_funding_rate` (hourly) and `funding_rate_8h`. Converting each with its own constant must land on the same APR, which gives a free internal consistency check.

- [ ] **Step 1: Write the failing test**

`tests/test_risex.py`:
```python
from __future__ import annotations
import pytest
from funding_arb.venues.risex import RisexAdapter

def test_btc_apr_uses_hourly_constant(risex_raw):
    quotes = RisexAdapter().parse(risex_raw, now=0.0)
    btc = [q for q in quotes if q.base == "BTC"][0]
    assert btc.native_rate == pytest.approx(-3.39442964322e-07)
    assert btc.apr == pytest.approx(-3.39442964322e-07 * 8760)
    assert btc.native_interval_s == 3600

def test_dual_field_selfcheck_agrees(risex_raw):
    a = RisexAdapter()
    for m in risex_raw["data"]["markets"]:
        if not m.get("active"):
            continue
        if float(m["funding_rate_8h"]) == 0:
            continue
        assert a.selfcheck_ratio(m) == pytest.approx(1.0, rel=1e-6), m["display_name"]

def test_pair_notation_canonicalized(risex_raw):
    quotes = RisexAdapter().parse(risex_raw, now=0.0)
    assert "BTC" in {q.base for q in quotes}
    btc = [q for q in quotes if q.base == "BTC"][0]
    assert btc.venue_symbol == "BTC/USDC"

def test_inactive_markets_dropped():
    raw = {"data": {"markets": [
        {"display_name": "DEAD/USDC", "active": False, "mark_price": "1",
         "current_funding_rate": "0.1", "funding_rate_8h": "0.8",
         "funding_interval": "3600000000000", "next_funding_time": "0",
         "open_interest": "1"}]}}
    assert RisexAdapter().parse(raw, now=0.0) == []

def test_next_funding_time_converted_to_ms(risex_raw):
    quotes = RisexAdapter().parse(risex_raw, now=0.0)
    btc = [q for q in quotes if q.base == "BTC"][0]
    # API reports nanoseconds; we store milliseconds
    assert btc.next_funding_time_ms is not None
    assert 1e12 < btc.next_funding_time_ms < 1e13
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_risex.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'funding_arb.venues.risex'`

- [ ] **Step 3: Write minimal implementation**

`funding_arb/venues/risex.py`:
```python
from __future__ import annotations

import time
from typing import Any

from funding_arb.normalize import canon_symbol
from funding_arb.venues.base import FundingQuote, http_json

URL = "https://api.rise.trade/v1/markets"
HOURLY_TO_APR = 24 * 365   # 8760
EIGHT_HOUR_TO_APR = 3 * 365  # 1095


class RisexAdapter:
    name = "risex"

    def fetch(self) -> list[FundingQuote]:
        return self.parse(http_json(URL), now=time.time())

    def selfcheck_ratio(self, market: dict) -> float:
        """APR from the hourly field over APR from the 8h field. Should be 1.0."""
        hourly = float(market["current_funding_rate"]) * HOURLY_TO_APR
        eight = float(market["funding_rate_8h"]) * EIGHT_HOUR_TO_APR
        if eight == 0:
            return 1.0 if hourly == 0 else float("inf")
        return hourly / eight

    def parse(self, raw: Any, now: float) -> list[FundingQuote]:
        out: list[FundingQuote] = []
        for m in raw["data"]["markets"]:
            if not m.get("active"):
                continue
            base, mult = canon_symbol(m["display_name"])
            mark = float(m["mark_price"])
            nft = m.get("next_funding_time")
            out.append(
                FundingQuote(
                    venue=self.name,
                    base=base,
                    venue_symbol=m["display_name"],
                    multiplier=mult,
                    asset_class="unknown",
                    apr=float(m["current_funding_rate"]) * HOURLY_TO_APR,
                    native_rate=float(m["current_funding_rate"]),
                    native_interval_s=int(int(m.get("funding_interval") or 3600000000000) // 1_000_000_000),
                    mark_price=mark,
                    open_interest_usd=float(m.get("open_interest") or 0.0) * mark,
                    next_funding_time_ms=(int(nft) // 1_000_000) if nft else None,
                    quoted_spread_bps=None,
                    fetched_at=now,
                )
            )
        return out
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_risex.py -v`
Expected: PASS, 5 passed

- [ ] **Step 5: Commit**

```bash
git add funding_arb/venues/risex.py tests/test_risex.py
git commit -m "feat: RISEx adapter with dual-field self-check"
```

---

### Task 7: Calibration guard

**Files:**
- Create: `funding_arb/calibrate.py`
- Create: `tests/test_calibrate.py`

**Interfaces:**
- Consumes: `FundingQuote`; `LighterAdapter.reference_rates` (Task 4)
- Produces: `CalibrationError(Exception)`, `CalibrationReport` dataclass with fields `ratios: dict[str, float]`, `hl_cross_ratio: float`, `binance_anchor: float`, `ok: bool`, `failures: tuple[str, ...]`, `skipped: tuple[str, ...]`; and `calibrate(quotes, references, *, strict=True) -> CalibrationReport`

Reference-dependent checks (1 and 2) are **skipped, not failed**, when Lighter is unavailable — a venue being down is not unit drift, and aborting there would contradict the per-venue degradation in Task 12. Check 3 needs only Hyperliquid quotes and always runs.

Three checks, per spec:
1. HL's own API against Lighter's mirror of HL — **median ratio in `[0.75, 1.33]`** (tight, because it is one quantity from two independent sources; measured 0.96)
2. Binance BTC from Lighter's payload near `1e-4` per 8h — an absolute anchor, accepted in `[5e-5, 2e-4]`
3. Per venue, median ratio of its APR to the HL reference in **`[0.25, 4.0]`** (loose, because venues genuinely differ; the wrong Variational reading is off by 1095x)

Only symbols where the reference APR exceeds 0.02 in absolute value enter a median, because near-zero denominators make ratios explode.

- [ ] **Step 1: Write the failing test**

`tests/test_calibrate.py`:
```python
from __future__ import annotations
import dataclasses, pytest
from funding_arb.calibrate import calibrate, CalibrationError
from funding_arb.venues.hyperliquid import HyperliquidAdapter
from funding_arb.venues.lighter import LighterAdapter
from funding_arb.venues.variational import VariationalAdapter
from funding_arb.venues.risex import RisexAdapter

@pytest.fixture
def all_quotes(hl_raw, lighter_funding_raw, lighter_books_raw, variational_raw, risex_raw):
    return (HyperliquidAdapter().parse(hl_raw, 0.0)
            + LighterAdapter().parse(lighter_funding_raw, lighter_books_raw, 0.0)
            + VariationalAdapter().parse(variational_raw, 0.0)
            + RisexAdapter().parse(risex_raw, 0.0))

@pytest.fixture
def refs(lighter_funding_raw):
    return LighterAdapter().reference_rates(lighter_funding_raw)

def test_real_fixtures_pass_calibration(all_quotes, refs):
    rep = calibrate(all_quotes, refs)
    assert rep.ok, rep.failures
    # measured against the committed fixtures: exactly 1.0000
    assert 0.75 <= rep.hl_cross_ratio <= 1.33
    assert 5e-5 <= rep.binance_anchor <= 2e-4
    # measured: lighter 0.96, variational 1.00, risex 1.34
    for venue, ratio in rep.ratios.items():
        assert 0.25 <= ratio <= 4.0, (venue, ratio)

def test_thin_sample_venue_is_skipped_not_failed():
    """A median over a couple of symbols is noise, not evidence of drift."""
    from funding_arb.venues.base import FundingQuote
    def q(venue, base, apr):
        return FundingQuote(venue=venue, base=base, venue_symbol=base, multiplier=1,
                            asset_class="crypto", apr=apr, native_rate=apr,
                            native_interval_s=3600, mark_price=1.0,
                            open_interest_usd=1e9, next_funding_time_ms=None,
                            quoted_spread_bps=None, fetched_at=0.0)
    quotes = [q("hyperliquid", "A", 0.10), q("risex", "A", 9.0)]  # wildly off, n=1
    rep = calibrate(quotes, {}, strict=True)
    assert rep.ok
    assert any("only 1 samples" in s for s in rep.skipped)

def test_variational_scaled_by_interval_is_rejected(all_quotes, refs):
    """The exact bug the guard exists to catch: treating funding_rate as per-8h."""
    broken = [dataclasses.replace(q, apr=q.apr * 1095) if q.venue == "variational" else q
              for q in all_quotes]
    with pytest.raises(CalibrationError, match="variational"):
        calibrate(broken, refs)

def test_variational_read_as_percent_is_rejected(all_quotes, refs):
    broken = [dataclasses.replace(q, apr=q.apr * 10.95) if q.venue == "variational" else q
              for q in all_quotes]
    with pytest.raises(CalibrationError):
        calibrate(broken, refs)

def test_strict_false_reports_without_raising(all_quotes, refs):
    broken = [dataclasses.replace(q, apr=q.apr * 1095) if q.venue == "variational" else q
              for q in all_quotes]
    rep = calibrate(broken, refs, strict=False)
    assert rep.ok is False
    assert any("variational" in f for f in rep.failures)

def test_lighter_wrong_constant_is_rejected(all_quotes, refs):
    broken = [dataclasses.replace(q, apr=q.apr * 8.0) if q.venue == "lighter" else q
              for q in all_quotes]
    with pytest.raises(CalibrationError, match="lighter"):
        calibrate(broken, refs)

def test_missing_references_skip_rather_than_fail(all_quotes):
    """Lighter being down must not abort the run - that is degradation, not drift."""
    rep = calibrate(all_quotes, {})
    assert rep.ok, rep.failures
    assert any("mirror" in s for s in rep.skipped)
    assert any("binance" in s for s in rep.skipped)
    assert "variational" in rep.ratios   # check 3 still ran

def test_unit_drift_still_caught_without_references(all_quotes):
    broken = [dataclasses.replace(q, apr=q.apr * 1095) if q.venue == "variational" else q
              for q in all_quotes]
    with pytest.raises(CalibrationError, match="variational"):
        calibrate(broken, {})
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_calibrate.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'funding_arb.calibrate'`

- [ ] **Step 3: Write minimal implementation**

`funding_arb/calibrate.py`:
```python
from __future__ import annotations

import statistics
from dataclasses import dataclass, field

from funding_arb.venues.base import FundingQuote

# One quantity from two independent sources — tight band.
HL_CROSS_BAND = (0.75, 1.33)
# Venues genuinely disagree; this only catches order-of-magnitude unit drift.
VENUE_BAND = (0.25, 4.0)
BINANCE_ANCHOR_BAND = (5e-5, 2e-4)
# Ratios against a near-zero reference explode, so ignore those symbols.
MIN_REF_APR = 0.02
# A median over a handful of symbols is noise. RISEx overlaps Hyperliquid on only
# ~14 usable symbols, so below this the check is skipped rather than risked.
MIN_SAMPLES = 5


class CalibrationError(Exception):
    pass


@dataclass(frozen=True)
class CalibrationReport:
    ratios: dict[str, float] = field(default_factory=dict)
    hl_cross_ratio: float = float("nan")
    binance_anchor: float = float("nan")
    ok: bool = True
    failures: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()

    def render(self) -> str:
        lines = [
            f"  HL own vs Lighter's HL mirror : {self.hl_cross_ratio:.4f}  "
            f"(band {HL_CROSS_BAND[0]}-{HL_CROSS_BAND[1]})",
            f"  Binance BTC 8h anchor         : {self.binance_anchor:.3e}  "
            f"(band {BINANCE_ANCHOR_BAND[0]:.0e}-{BINANCE_ANCHOR_BAND[1]:.0e})",
        ]
        for venue, ratio in sorted(self.ratios.items()):
            flag = "" if VENUE_BAND[0] <= ratio <= VENUE_BAND[1] else "   <-- OUT OF BAND"
            lines.append(f"  {venue:<14s} median ratio vs HL : {ratio:10.4f}{flag}")
        for note in self.skipped:
            lines.append(f"  skipped: {note}")
        return "\n".join(lines)


def _median_ratio(
    quotes: list[FundingQuote], reference: dict[str, float]
) -> tuple[float | None, int]:
    ratios = []
    for q in quotes:
        ref = reference.get(q.base)
        if ref is None or abs(ref) < MIN_REF_APR:
            continue
        ratios.append(abs(q.apr) / abs(ref))
    if not ratios:
        return None, 0
    return statistics.median(ratios), len(ratios)


def calibrate(
    quotes: list[FundingQuote],
    references: dict[str, dict[str, float]],
    *,
    strict: bool = True,
) -> CalibrationReport:
    """Verify unit constants against independent references. Raises unless strict=False."""
    failures: list[str] = []
    skipped: list[str] = []

    by_venue: dict[str, list[FundingQuote]] = {}
    for q in quotes:
        by_venue.setdefault(q.venue, []).append(q)

    hl_ref = {q.base: q.apr for q in by_venue.get("hyperliquid", [])}
    mirror = references.get("hyperliquid", {})

    # Check 1 — HL against Lighter's mirror of HL. Skipped if Lighter is unavailable:
    # a missing reference is degradation, not unit drift.
    cross_ratios = [
        abs(mirror[b]) / abs(a)
        for b, a in hl_ref.items()
        if b in mirror and abs(a) >= MIN_REF_APR
    ]
    if cross_ratios:
        hl_cross = statistics.median(cross_ratios)
        if not (HL_CROSS_BAND[0] <= hl_cross <= HL_CROSS_BAND[1]):
            failures.append(
                f"hyperliquid/lighter-mirror cross-check ratio {hl_cross:.4f} "
                f"outside {HL_CROSS_BAND}"
            )
    else:
        hl_cross = float("nan")
        skipped.append("hyperliquid/lighter-mirror cross-check (no reference rates)")

    # Check 2 — Binance BTC absolute anchor, backed out of the APR conversion.
    binance_btc = references.get("binance", {}).get("BTC")
    if binance_btc is None:
        anchor = float("nan")
        skipped.append("binance BTC anchor (no reference rates)")
    else:
        anchor = binance_btc / 1095
        if not (BINANCE_ANCHOR_BAND[0] <= anchor <= BINANCE_ANCHOR_BAND[1]):
            failures.append(
                f"binance BTC 8h anchor {anchor:.3e} outside {BINANCE_ANCHOR_BAND}"
            )

    # Check 3 — each venue against the HL reference.
    ratios: dict[str, float] = {}
    for venue, vq in by_venue.items():
        if venue == "hyperliquid":
            continue
        ratio, n = _median_ratio(vq, hl_ref)
        if ratio is None:
            skipped.append(f"{venue} vs hyperliquid (no overlapping symbols)")
            continue
        ratios[venue] = ratio
        if n < MIN_SAMPLES:
            skipped.append(f"{venue} vs hyperliquid (only {n} samples, need {MIN_SAMPLES})")
            continue
        if not (VENUE_BAND[0] <= ratio <= VENUE_BAND[1]):
            failures.append(
                f"{venue} median ratio {ratio:.4f} vs hyperliquid outside {VENUE_BAND} "
                f"— unit constant is probably wrong"
            )

    report = CalibrationReport(
        ratios=ratios,
        hl_cross_ratio=hl_cross,
        binance_anchor=anchor,
        ok=not failures,
        failures=tuple(failures),
        skipped=tuple(skipped),
    )
    if failures and strict:
        raise CalibrationError(
            "calibration failed, refusing to emit signals:\n"
            + "\n".join(f"  - {f}" for f in failures)
            + "\n\n"
            + report.render()
        )
    return report
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_calibrate.py -v`
Expected: PASS, 8 passed

- [ ] **Step 5: Commit**

```bash
git add funding_arb/calibrate.py tests/test_calibrate.py
git commit -m "feat: calibration guard that aborts on unit drift"
```

---

### Task 8: Cost model

**Files:**
- Create: `funding_arb/costs.py`
- Create: `tests/test_costs.py`

**Interfaces:**
- Consumes: `FundingQuote`; `FALLBACK_SPREAD_BPS` (Task 5)
- Produces: `TAKER_FEE: dict[str, float]`, `leg_cost(q: FundingQuote) -> float`, `round_trip_cost(a: FundingQuote, b: FundingQuote) -> float`

Round trip is both legs, entry and exit: `(leg_cost(a) + leg_cost(b)) * 2`.

- [ ] **Step 1: Write the failing test**

`tests/test_costs.py`:
```python
from __future__ import annotations
import pytest
from funding_arb.costs import leg_cost, round_trip_cost, TAKER_FEE
from funding_arb.venues.base import FundingQuote

def _q(venue, spread_bps=None):
    return FundingQuote(venue=venue, base="BTC", venue_symbol="BTC", multiplier=1,
                        asset_class="crypto", apr=0.1, native_rate=0.0,
                        native_interval_s=3600, mark_price=1.0, open_interest_usd=1e9,
                        next_funding_time_ms=None, quoted_spread_bps=spread_bps,
                        fetched_at=0.0)

def test_fee_venue_costs_are_the_taker_fee():
    assert leg_cost(_q("hyperliquid")) == pytest.approx(0.00045)
    assert leg_cost(_q("risex")) == pytest.approx(0.00030)

def test_lighter_is_zero_fee():
    assert leg_cost(_q("lighter")) == 0.0
    assert TAKER_FEE["lighter"] == 0.0

def test_variational_cost_is_its_quoted_spread():
    assert leg_cost(_q("variational", spread_bps=1.08)) == pytest.approx(1.08 / 1e4)

def test_variational_without_spread_is_not_free():
    cost = leg_cost(_q("variational", spread_bps=None))
    assert cost > 0, "a missing spread must never be treated as zero cost"

def test_round_trip_charges_both_legs_twice():
    rt = round_trip_cost(_q("lighter"), _q("hyperliquid"))
    assert rt == pytest.approx((0.0 + 0.00045) * 2)   # 9 bps

def test_known_pair_round_trips():
    assert round_trip_cost(_q("lighter"), _q("risex")) == pytest.approx(0.0006)
    assert round_trip_cost(_q("hyperliquid"), _q("risex")) == pytest.approx(0.0015)

def test_unknown_venue_raises_rather_than_defaulting_to_zero():
    with pytest.raises(KeyError):
        leg_cost(_q("some_new_dex"))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_costs.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'funding_arb.costs'`

- [ ] **Step 3: Write minimal implementation**

`funding_arb/costs.py`:
```python
from __future__ import annotations

from funding_arb.venues.base import FundingQuote
from funding_arb.venues.variational import FALLBACK_SPREAD_BPS

# Taker fees as decimals. Lighter's zero is confirmed from its own API.
TAKER_FEE: dict[str, float] = {
    "hyperliquid": 0.00045,
    "lighter": 0.0,
    "risex": 0.00030,
}


def leg_cost(q: FundingQuote) -> float:
    """Cost of crossing on one venue, one side, as a fraction of notional."""
    if q.venue == "variational":
        # No explicit fee — the cost is the quoted spread.
        bps = q.quoted_spread_bps if q.quoted_spread_bps is not None else FALLBACK_SPREAD_BPS
        return bps / 1e4
    return TAKER_FEE[q.venue]  # unknown venue raises rather than reading as free


def round_trip_cost(a: FundingQuote, b: FundingQuote) -> float:
    """Both legs, entry and exit."""
    return (leg_cost(a) + leg_cost(b)) * 2
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_costs.py -v`
Expected: PASS, 7 passed

- [ ] **Step 5: Commit**

```bash
git add funding_arb/costs.py tests/test_costs.py
git commit -m "feat: cost model mixing fee venues and spread venues"
```

---

### Task 9: Pair enumeration and mirror detection

**Files:**
- Create: `funding_arb/pairs.py`
- Create: `tests/test_pairs.py`

**Interfaces:**
- Consumes: `FundingQuote`
- Produces: `SpreadRow` frozen dataclass with fields `base: str`, `short_quote: FundingQuote`, `long_quote: FundingQuote`, `gross_apr: float`, `mirrored: bool`; and `enumerate_pairs(quotes: list[FundingQuote]) -> list[SpreadRow]`; constant `MIRROR_EPS = 1e-6`

**This task owns the sign convention.** `short_quote` is always the higher-APR venue. Longs pay shorts under a positive rate, so you short where the rate is highest and long where it is lowest. `short_venue` / `long_venue` convenience properties read off those quotes.

- [ ] **Step 1: Write the failing test**

`tests/test_pairs.py`:
```python
from __future__ import annotations
import pytest
from funding_arb.pairs import enumerate_pairs, SpreadRow, MIRROR_EPS
from funding_arb.venues.base import FundingQuote

def _q(venue, base, apr, mult=1, sym=None):
    return FundingQuote(venue=venue, base=base, venue_symbol=sym or base, multiplier=mult,
                        asset_class="crypto", apr=apr, native_rate=apr,
                        native_interval_s=3600, mark_price=100.0, open_interest_usd=1e9,
                        next_funding_time_ms=None, quoted_spread_bps=None, fetched_at=0.0)

def test_short_leg_is_the_higher_apr_venue():
    rows = enumerate_pairs([_q("hyperliquid", "BTC", 0.10), _q("risex", "BTC", -0.02)])
    assert len(rows) == 1
    r = rows[0]
    assert r.short_venue == "hyperliquid"   # you SHORT where longs pay most
    assert r.long_venue == "risex"
    assert r.gross_apr == pytest.approx(0.12)

def test_sign_convention_holds_when_order_reversed():
    rows = enumerate_pairs([_q("risex", "BTC", -0.02), _q("hyperliquid", "BTC", 0.10)])
    assert rows[0].short_venue == "hyperliquid"

def test_gross_apr_is_never_negative():
    rows = enumerate_pairs([_q("a", "X", -0.5), _q("b", "X", -0.9)])
    assert rows[0].gross_apr >= 0

def test_k_and_thousand_prefixed_contracts_pair_up():
    rows = enumerate_pairs([
        _q("hyperliquid", "PEPE", 0.30, mult=1000, sym="kPEPE"),
        _q("lighter", "PEPE", 0.05, mult=1000, sym="1000PEPE"),
    ])
    assert len(rows) == 1
    assert rows[0].base == "PEPE"
    assert rows[0].short_quote.venue_symbol == "kPEPE"

def test_identical_rates_flagged_mirrored():
    rows = enumerate_pairs([_q("hyperliquid", "X", 0.05), _q("variational", "X", 0.05)])
    assert rows[0].mirrored is True
    assert rows[0].gross_apr < MIRROR_EPS

def test_all_venue_combinations_enumerated():
    quotes = [_q(v, "BTC", i * 0.01) for i, v in
              enumerate(["hyperliquid", "lighter", "variational", "risex"])]
    rows = enumerate_pairs(quotes)
    assert len(rows) == 6      # C(4,2)

def test_symbol_on_one_venue_produces_no_row():
    assert enumerate_pairs([_q("hyperliquid", "LONELY", 0.5)]) == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_pairs.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'funding_arb.pairs'`

- [ ] **Step 3: Write minimal implementation**

`funding_arb/pairs.py`:
```python
from __future__ import annotations

import itertools
from dataclasses import dataclass

from funding_arb.venues.base import FundingQuote

MIRROR_EPS = 1e-6


@dataclass(frozen=True)
class SpreadRow:
    base: str
    short_quote: FundingQuote  # higher APR — short this leg
    long_quote: FundingQuote   # lower APR — long this leg
    gross_apr: float
    mirrored: bool

    @property
    def short_venue(self) -> str:
        return self.short_quote.venue

    @property
    def long_venue(self) -> str:
        return self.long_quote.venue


def enumerate_pairs(quotes: list[FundingQuote]) -> list[SpreadRow]:
    """Every venue pair for every base present on at least two venues."""
    by_base: dict[str, list[FundingQuote]] = {}
    for q in quotes:
        by_base.setdefault(q.base, []).append(q)

    rows: list[SpreadRow] = []
    for base, qs in by_base.items():
        if len(qs) < 2:
            continue
        for a, b in itertools.combinations(sorted(qs, key=lambda x: x.venue), 2):
            # Positive funding means longs pay shorts, so short the higher rate.
            short_q, long_q = (a, b) if a.apr >= b.apr else (b, a)
            gross = short_q.apr - long_q.apr
            rows.append(
                SpreadRow(
                    base=base,
                    short_quote=short_q,
                    long_quote=long_q,
                    gross_apr=gross,
                    mirrored=gross < MIRROR_EPS,
                )
            )
    return rows
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_pairs.py -v`
Expected: PASS, 7 passed

- [ ] **Step 5: Commit**

```bash
git add funding_arb/pairs.py tests/test_pairs.py
git commit -m "feat: pair enumeration with sign convention and mirror detection"
```

---

### Task 10: Ranking, settlement timing and gates

**Files:**
- Create: `funding_arb/rank.py`
- Create: `tests/test_rank.py`

**Interfaces:**
- Consumes: `SpreadRow` (Task 9), `round_trip_cost` (Task 8)
- Produces: `RankedRow` frozen dataclass with fields `row: SpreadRow`, `rt_cost: float`, `net_apr: float`, `breakeven_days: float`, `min_hold_days: float`, `tags: tuple[str, ...]`, `passes: bool`, `reject_reason: str | None`; `rank(rows, *, hold_days=7.0, min_oi_usd=250_000.0, now_ms, include_rwa=False) -> list[RankedRow]`; `drop_stale(quotes, *, now, max_age_s=120.0) -> tuple[list[FundingQuote], list[str]]`; constants `DEFAULT_HOLD_DAYS = 7.0`, `MIN_OI_USD = 250_000.0`, `SUSPECT_APR = 5.0`, `MAX_AGE_S = 120.0`

Economics, per spec:
```
net_apr(H)  = gross_apr - 365 * rt_cost / H
breakeven_H = 365 * rt_cost / gross_apr
```
`min_hold_days` is the longest wait to the next settlement across the two legs. Where `next_funding_time_ms` is unknown, the funding interval is a conservative upper bound.

- [ ] **Step 1: Write the failing test**

`tests/test_rank.py`:
```python
from __future__ import annotations
import pytest
from funding_arb.pairs import enumerate_pairs
from funding_arb.rank import rank, drop_stale, SUSPECT_APR
from funding_arb.venues.base import FundingQuote

NOW_MS = 1_789_336_800_000

def _q(venue, base, apr, oi=1e9, cls="crypto", interval=3600, nft=None, spread=None):
    return FundingQuote(venue=venue, base=base, venue_symbol=base, multiplier=1,
                        asset_class=cls, apr=apr, native_rate=apr,
                        native_interval_s=interval, mark_price=100.0,
                        open_interest_usd=oi, next_funding_time_ms=nft,
                        quoted_spread_bps=spread, fetched_at=0.0)

def _rank(quotes, **kw):
    kw.setdefault("now_ms", NOW_MS)
    return rank(enumerate_pairs(quotes), **kw)

def test_breakeven_and_net_match_hand_computation():
    # lighter/risex round trip = (0 + 0.0003) * 2 = 0.0006
    out = _rank([_q("lighter", "X", 0.12), _q("risex", "X", 0.00)], hold_days=7.0)
    r = out[0]
    assert r.rt_cost == pytest.approx(0.0006)
    assert r.breakeven_days == pytest.approx(365 * 0.0006 / 0.12)      # 1.825
    assert r.net_apr == pytest.approx(0.12 - 365 * 0.0006 / 7.0)       # ~0.08871

def test_sorted_by_net_apr_descending():
    out = _rank([_q("lighter", "A", 0.50), _q("risex", "A", 0.0),
                 _q("lighter", "B", 0.10), _q("risex", "B", 0.0)])
    passing = [r for r in out if r.passes]
    assert passing[0].row.base == "A"
    assert passing[0].net_apr > passing[1].net_apr

def test_timing_tag_when_breakeven_shorter_than_slow_leg():
    # hourly leg vs 8h leg, huge spread -> breakeven far under one 8h settlement
    out = _rank([_q("risex", "X", 1.40, interval=3600),
                 _q("lighter", "X", 0.0, interval=28800)])
    r = out[0]
    assert r.breakeven_days < r.min_hold_days
    assert "TIMING" in r.tags

def test_no_timing_tag_when_breakeven_exceeds_settlement():
    out = _rank([_q("hyperliquid", "X", 0.05, interval=3600),
                 _q("risex", "X", 0.0, interval=3600)])
    assert "TIMING" not in out[0].tags

def test_min_hold_uses_next_funding_time_when_known():
    nft = NOW_MS + 2 * 3600 * 1000          # 2 hours out
    out = _rank([_q("risex", "X", 0.5, interval=3600, nft=nft),
                 _q("hyperliquid", "X", 0.0, interval=3600)])
    assert out[0].min_hold_days == pytest.approx(2 / 24, rel=1e-3)

def test_thin_leg_is_gated_out():
    out = _rank([_q("lighter", "X", 0.5, oi=1_000), _q("risex", "X", 0.0, oi=1e9)],
                min_oi_usd=250_000.0)
    assert "THIN" in out[0].tags
    assert out[0].passes is False
    assert "THIN" in (out[0].reject_reason or "")

def test_rwa_excluded_by_default_and_included_on_request():
    quotes = [_q("lighter", "SNDK", 1.4, cls="rwa"), _q("risex", "SNDK", 0.0, cls="rwa")]
    assert _rank(quotes)[0].passes is False
    assert _rank(quotes, include_rwa=True)[0].passes is True

def test_unknown_class_excluded_by_default():
    quotes = [_q("lighter", "WIF", 0.4, cls="unknown"), _q("risex", "WIF", 0.0, cls="unknown")]
    assert _rank(quotes)[0].passes is False

def test_suspect_tag_on_absurd_spread():
    out = _rank([_q("lighter", "X", SUSPECT_APR + 1.0), _q("risex", "X", 0.0)])
    assert "SUSPECT" in out[0].tags

def test_zero_leg_tagged():
    out = _rank([_q("lighter", "X", 0.4), _q("risex", "X", 0.0)])
    assert "ZERO_LEG" in out[0].tags

def test_mirrored_rows_never_pass():
    out = _rank([_q("hyperliquid", "X", 0.05), _q("variational", "X", 0.05, spread=1.0)])
    assert "MIRRORED" in out[0].tags
    assert out[0].passes is False

def test_negative_net_does_not_pass():
    # tiny spread, expensive pair -> net negative at 7d
    out = _rank([_q("hyperliquid", "X", 0.001), _q("risex", "X", 0.0)], hold_days=7.0)
    assert out[0].net_apr < 0
    assert out[0].passes is False

def test_stale_venue_is_dropped_and_named():
    import dataclasses
    fresh = _q("lighter", "X", 0.1)
    stale = dataclasses.replace(_q("risex", "X", 0.0), fetched_at=0.0)
    fresh = dataclasses.replace(fresh, fetched_at=1000.0)
    kept, dropped = drop_stale([fresh, stale], now=1000.0, max_age_s=120.0)
    assert dropped == ["risex"]
    assert [q.venue for q in kept] == ["lighter"]

def test_fresh_venues_all_kept():
    import dataclasses
    qs = [dataclasses.replace(_q("lighter", "X", 0.1), fetched_at=990.0),
          dataclasses.replace(_q("risex", "X", 0.0), fetched_at=1000.0)]
    kept, dropped = drop_stale(qs, now=1000.0, max_age_s=120.0)
    assert dropped == []
    assert len(kept) == 2

def test_stale_drop_is_whole_venue_not_single_quote():
    import dataclasses
    qs = [dataclasses.replace(_q("risex", "A", 0.1), fetched_at=0.0),
          dataclasses.replace(_q("risex", "B", 0.2), fetched_at=1000.0)]
    kept, dropped = drop_stale(qs, now=1000.0, max_age_s=120.0)
    assert dropped == ["risex"]
    assert kept == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_rank.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'funding_arb.rank'`

- [ ] **Step 3: Write minimal implementation**

`funding_arb/rank.py`:
```python
from __future__ import annotations

from dataclasses import dataclass

from funding_arb.costs import round_trip_cost
from funding_arb.pairs import SpreadRow
from funding_arb.venues.base import FundingQuote

DEFAULT_HOLD_DAYS = 7.0
MIN_OI_USD = 250_000.0
SUSPECT_APR = 5.0          # 500% APR — a stale quote until proven otherwise
MAX_AGE_S = 120.0          # a venue payload older than this is excluded outright
MS_PER_DAY = 86_400_000.0


def drop_stale(
    quotes: list[FundingQuote],
    *,
    now: float,
    max_age_s: float = MAX_AGE_S,
) -> tuple[list[FundingQuote], list[str]]:
    """Exclude whole venues whose payload is stale. Returns (kept, dropped venue names).

    Staleness is a property of a fetch, not of a symbol, so if any quote from a venue
    is stale the whole venue goes — a half-stale venue would pair fresh prices against
    old ones.
    """
    stale_venues = {q.venue for q in quotes if (now - q.fetched_at) > max_age_s}
    kept = [q for q in quotes if q.venue not in stale_venues]
    return kept, sorted(stale_venues)


@dataclass(frozen=True)
class RankedRow:
    row: SpreadRow
    rt_cost: float
    net_apr: float
    breakeven_days: float
    min_hold_days: float
    tags: tuple[str, ...]
    passes: bool
    reject_reason: str | None


def _days_to_settle(q: FundingQuote, now_ms: int) -> float:
    """Time until this leg next pays. Falls back to the interval when unknown."""
    if q.next_funding_time_ms:
        delta = (q.next_funding_time_ms - now_ms) / MS_PER_DAY
        if delta > 0:
            return delta
    return q.native_interval_s / 86_400.0


def rank(
    rows: list[SpreadRow],
    *,
    hold_days: float = DEFAULT_HOLD_DAYS,
    min_oi_usd: float = MIN_OI_USD,
    now_ms: int,
    include_rwa: bool = False,
) -> list[RankedRow]:
    out: list[RankedRow] = []
    for row in rows:
        rt = round_trip_cost(row.short_quote, row.long_quote)
        gross = row.gross_apr
        net = gross - 365.0 * rt / hold_days
        breakeven = (365.0 * rt / gross) if gross > 0 else float("inf")
        min_hold = max(
            _days_to_settle(row.short_quote, now_ms),
            _days_to_settle(row.long_quote, now_ms),
        )

        tags: list[str] = []
        if row.mirrored:
            tags.append("MIRRORED")
        if row.short_quote.apr == 0.0 or row.long_quote.apr == 0.0:
            tags.append("ZERO_LEG")
        if gross > SUSPECT_APR:
            tags.append("SUSPECT")
        if breakeven < min_hold:
            tags.append("TIMING")
        oi = min(row.short_quote.open_interest_usd or 0.0,
                 row.long_quote.open_interest_usd or 0.0)
        if oi < min_oi_usd:
            tags.append("THIN")

        classes = {row.short_quote.asset_class, row.long_quote.asset_class}
        reject: str | None = None
        if "MIRRORED" in tags:
            reject = "MIRRORED: venues are structurally pegged"
        elif "THIN" in tags:
            reject = f"THIN: min leg OI ${oi:,.0f} below ${min_oi_usd:,.0f}"
        elif not include_rwa and classes != {"crypto"}:
            reject = f"asset_class {sorted(classes)} excluded (use --include-rwa)"
        elif net <= 0:
            reject = f"net APR {net:.4f} not positive at {hold_days:g}d hold"

        out.append(
            RankedRow(
                row=row,
                rt_cost=rt,
                net_apr=net,
                breakeven_days=breakeven,
                min_hold_days=min_hold,
                tags=tuple(tags),
                passes=reject is None,
                reject_reason=reject,
            )
        )
    out.sort(key=lambda r: r.net_apr, reverse=True)
    return out
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_rank.py -v`
Expected: PASS, 15 passed

- [ ] **Step 5: Commit**

```bash
git add funding_arb/rank.py tests/test_rank.py
git commit -m "feat: ranking with settlement-timing correction and gates"
```

---

### Task 11: JSONL snapshot store

**Files:**
- Create: `funding_arb/store.py`
- Create: `tests/test_store.py`

**Interfaces:**
- Consumes: `RankedRow` (Task 10)
- Produces: `append_snapshot(rows: list[RankedRow], run_id: str, root: pathlib.Path) -> pathlib.Path`, `row_to_record(r: RankedRow, run_id: str) -> dict`

Write-only. Files are `snapshots/YYYY-MM.jsonl`, one JSON object per row per run, so persistence can be studied later without re-fetching. `snapshots/` is already gitignored.

- [ ] **Step 1: Write the failing test**

`tests/test_store.py`:
```python
from __future__ import annotations
import json
from funding_arb.pairs import enumerate_pairs
from funding_arb.rank import rank
from funding_arb.store import append_snapshot, row_to_record
from funding_arb.venues.base import FundingQuote

NOW_MS = 1_789_336_800_000

def _q(venue, apr):
    return FundingQuote(venue=venue, base="BTC", venue_symbol="BTC", multiplier=1,
                        asset_class="crypto", apr=apr, native_rate=apr,
                        native_interval_s=3600, mark_price=77_300.0,
                        open_interest_usd=1e9, next_funding_time_ms=None,
                        quoted_spread_bps=None, fetched_at=0.0)

def _rows():
    return rank(enumerate_pairs([_q("lighter", 0.12), _q("risex", 0.0)]), now_ms=NOW_MS)

def test_record_carries_the_audit_fields():
    rec = row_to_record(_rows()[0], run_id="r1")
    for key in ("run_id", "base", "short_venue", "long_venue", "gross_apr",
                "rt_cost", "net_apr", "breakeven_days", "min_hold_days",
                "tags", "passes", "short_native_rate", "long_native_rate",
                "short_native_interval_s", "long_native_interval_s"):
        assert key in rec, key
    assert rec["run_id"] == "r1"
    assert rec["short_venue"] == "lighter"

def test_append_creates_month_file_and_is_appendable(tmp_path):
    p1 = append_snapshot(_rows(), run_id="r1", root=tmp_path)
    assert p1.exists() and p1.name.endswith(".jsonl")
    assert p1.parent.name == "snapshots"
    p2 = append_snapshot(_rows(), run_id="r2", root=tmp_path)
    assert p1 == p2
    lines = p1.read_text().strip().splitlines()
    assert len(lines) == 2
    assert {json.loads(l)["run_id"] for l in lines} == {"r1", "r2"}

def test_every_line_is_valid_json(tmp_path):
    path = append_snapshot(_rows(), run_id="r1", root=tmp_path)
    for line in path.read_text().strip().splitlines():
        json.loads(line)

def test_rejected_rows_are_persisted_too(tmp_path):
    rows = rank(enumerate_pairs([_q("hyperliquid", 0.001), _q("risex", 0.0)]), now_ms=NOW_MS)
    assert rows[0].passes is False
    path = append_snapshot(rows, run_id="r1", root=tmp_path)
    rec = json.loads(path.read_text().strip().splitlines()[0])
    assert rec["passes"] is False
    assert rec["reject_reason"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_store.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'funding_arb.store'`

- [ ] **Step 3: Write minimal implementation**

`funding_arb/store.py`:
```python
from __future__ import annotations

import json
import pathlib
import time

from funding_arb.rank import RankedRow


def row_to_record(r: RankedRow, run_id: str) -> dict:
    s, l = r.row.short_quote, r.row.long_quote
    return {
        "run_id": run_id,
        "ts": time.time(),
        "base": r.row.base,
        "short_venue": s.venue,
        "long_venue": l.venue,
        "short_symbol": s.venue_symbol,
        "long_symbol": l.venue_symbol,
        "short_multiplier": s.multiplier,
        "long_multiplier": l.multiplier,
        "asset_class": s.asset_class,
        "short_apr": s.apr,
        "long_apr": l.apr,
        # raw values retained so any row can be reconstructed and audited
        "short_native_rate": s.native_rate,
        "long_native_rate": l.native_rate,
        "short_native_interval_s": s.native_interval_s,
        "long_native_interval_s": l.native_interval_s,
        "short_mark": s.mark_price,
        "long_mark": l.mark_price,
        "min_oi_usd": min(s.open_interest_usd or 0.0, l.open_interest_usd or 0.0),
        "gross_apr": r.row.gross_apr,
        "rt_cost": r.rt_cost,
        "net_apr": r.net_apr,
        "breakeven_days": (None if r.breakeven_days == float("inf") else r.breakeven_days),
        "min_hold_days": r.min_hold_days,
        "tags": list(r.tags),
        "passes": r.passes,
        "reject_reason": r.reject_reason,
    }


def append_snapshot(rows: list[RankedRow], run_id: str, root: pathlib.Path) -> pathlib.Path:
    """Append one line per row to snapshots/YYYY-MM.jsonl. Write-only."""
    directory = pathlib.Path(root) / "snapshots"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{time.strftime('%Y-%m')}.jsonl"
    with path.open("a", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(row_to_record(r, run_id)) + "\n")
    return path
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_store.py -v`
Expected: PASS, 4 passed

- [ ] **Step 5: Commit**

```bash
git add funding_arb/store.py tests/test_store.py
git commit -m "feat: JSONL snapshot append for later persistence study"
```

---

### Task 12: CLI wiring, venue degradation, live smoke test

**Files:**
- Create: `funding_arb/cli.py`
- Create: `tests/test_cli.py`
- Create: `tests/test_live_smoke.py`
- Create: `README.md`
- Modify: `funding_arb/venues/lighter.py` (add `fetch_references`)
- Modify: `pytest.ini` (add the `live` marker and default deselection)

**Interfaces:**
- Consumes: every prior task
- Produces: `collect(adapters, *, strict=True) -> tuple[list[FundingQuote], dict[str, dict[str, float]], list[str]]` returning quotes, references and the names of failed venues; `main(argv: list[str] | None = None) -> int`

`collect` is where per-venue isolation lives: one adapter raising degrades to the rest and the failure is named in the output rather than silently dropping pairs. The live smoke test is the only test that touches the network and is marked so it can be deselected.

- [ ] **Step 1: Write the failing test**

`tests/test_cli.py`:
```python
from __future__ import annotations
import json, pytest
from funding_arb.cli import collect, main

class _Good:
    name = "good"
    def __init__(self, quotes): self._q = quotes
    def fetch(self): return self._q

class _Bad:
    name = "bad"
    def fetch(self): raise RuntimeError("venue down")

def _quotes(hl_raw):
    from funding_arb.venues.hyperliquid import HyperliquidAdapter
    return HyperliquidAdapter().parse(hl_raw, now=0.0)

def test_failed_venue_degrades_rather_than_crashing(hl_raw):
    quotes, refs, failed = collect([_Good(_quotes(hl_raw)), _Bad()], strict=False)
    assert failed == ["bad"]
    assert len(quotes) > 0

def test_all_venues_failing_yields_empty_not_exception():
    quotes, refs, failed = collect([_Bad()], strict=False)
    assert quotes == []
    assert failed == ["bad"]

def test_stale_venue_is_reported_in_failed(tmp_path, monkeypatch, capsys, hl_raw):
    """A venue whose payload is old is excluded and named, not silently dropped."""
    from funding_arb.venues import hyperliquid, lighter, variational, risex
    old = _quotes(hl_raw)   # parsed with now=0.0, therefore ancient
    monkeypatch.setattr(hyperliquid.HyperliquidAdapter, "fetch", lambda self: old)
    for mod, cls in ((lighter, "LighterAdapter"), (variational, "VariationalAdapter"),
                     (risex, "RisexAdapter")):
        monkeypatch.setattr(getattr(mod, cls), "fetch", lambda self: [])
    monkeypatch.setattr(lighter.LighterAdapter, "fetch_references", lambda self: {})
    rc = main(["--json", "--snapshot-root", str(tmp_path)])
    assert rc == 2
    assert "stale" in capsys.readouterr().err

def test_main_json_output_is_parseable(tmp_path, monkeypatch, capsys,
                                       hl_raw, lighter_funding_raw, lighter_books_raw,
                                       variational_raw, risex_raw):
    from funding_arb.venues import hyperliquid, lighter, variational, risex
    monkeypatch.setattr(hyperliquid.HyperliquidAdapter, "fetch",
                        lambda self: self.parse(hl_raw, now=0.0))
    monkeypatch.setattr(lighter.LighterAdapter, "fetch",
                        lambda self: self.parse(lighter_funding_raw, lighter_books_raw, now=0.0))
    monkeypatch.setattr(lighter.LighterAdapter, "fetch_references",
                        lambda self: self.reference_rates(lighter_funding_raw))
    monkeypatch.setattr(variational.VariationalAdapter, "fetch",
                        lambda self: self.parse(variational_raw, now=0.0))
    monkeypatch.setattr(risex.RisexAdapter, "fetch",
                        lambda self: self.parse(risex_raw, now=0.0))

    # fixtures parse with now=0.0, so disable the staleness gate for this test
    rc = main(["--json", "--snapshot-root", str(tmp_path), "--max-age", "1e12"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert "rows" in payload and "calibration" in payload
    assert isinstance(payload["rows"], list)
    # rejected rows are included with reasons, not dropped
    assert any(r["passes"] is False and r["reject_reason"] for r in payload["rows"])
```

`tests/test_live_smoke.py`:
```python
from __future__ import annotations
import pytest
from funding_arb.cli import collect, ADAPTERS
from funding_arb.calibrate import calibrate

pytestmark = pytest.mark.live

def test_live_all_venues_fetch_and_calibrate():
    quotes, refs, failed = collect(ADAPTERS(), strict=False)
    assert not failed, f"venues failed: {failed}"
    venues = {q.venue for q in quotes}
    assert venues == {"hyperliquid", "lighter", "variational", "risex"}
    assert len(quotes) > 400
    report = calibrate(quotes, refs)
    assert report.ok, report.render()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_cli.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'funding_arb.cli'`

- [ ] **Step 3: Write minimal implementation**

Add to `pytest.ini`:
```ini
[pytest]
testpaths = tests
pythonpath = .
markers =
    live: hits real venue APIs (deselect with -m "not live")
addopts = -m "not live"
```

Add `fetch_references` to `LighterAdapter` in `funding_arb/venues/lighter.py`:
```python
    def fetch_references(self) -> dict[str, dict[str, float]]:
        return self.reference_rates(http_json(FUNDING_URL))
```

`funding_arb/cli.py`:
```python
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time
import uuid

from funding_arb.calibrate import CalibrationError, calibrate
from funding_arb.normalize import apply_class_map, build_class_map
from funding_arb.pairs import enumerate_pairs
from funding_arb.rank import DEFAULT_HOLD_DAYS, MAX_AGE_S, MIN_OI_USD, drop_stale, rank
from funding_arb.store import append_snapshot, row_to_record
from funding_arb.venues.base import FundingQuote
from funding_arb.venues.hyperliquid import HyperliquidAdapter
from funding_arb.venues.lighter import LighterAdapter
from funding_arb.venues.risex import RisexAdapter
from funding_arb.venues.variational import VariationalAdapter


def ADAPTERS():
    return [HyperliquidAdapter(), LighterAdapter(), VariationalAdapter(), RisexAdapter()]


def collect(adapters, *, strict: bool = True):
    """Fetch every venue. One failure degrades to the rest and is reported by name."""
    quotes: list[FundingQuote] = []
    references: dict[str, dict[str, float]] = {}
    failed: list[str] = []
    for adapter in adapters:
        try:
            quotes.extend(adapter.fetch())
            if hasattr(adapter, "fetch_references"):
                references = adapter.fetch_references()
        except Exception as exc:  # noqa: BLE001 - one venue must not sink the run
            failed.append(adapter.name)
            if strict:
                print(f"warning: {adapter.name} failed: {exc}", file=sys.stderr)
    return quotes, references, failed


def _fmt_table(ranked, limit: int) -> str:
    head = (f"{'SYM':<10}{'SHORT':<13}{'LONG':<13}{'GROSS%':>8}{'RT%':>7}"
            f"{'BE_D':>7}{'HOLD_D':>7}{'NET%':>8}  TAGS")
    lines = [head, "-" * len(head)]
    shown = [r for r in ranked if r.passes][:limit]
    for r in shown:
        lines.append(
            f"{r.row.base:<10}{r.row.short_venue:<13}{r.row.long_venue:<13}"
            f"{r.row.gross_apr*100:>8.1f}{r.rt_cost*100:>7.3f}"
            f"{r.breakeven_days:>7.2f}{r.min_hold_days:>7.2f}{r.net_apr*100:>8.1f}"
            f"  {','.join(r.tags)}"
        )
    if not shown:
        lines.append("(no rows passed the gates)")
    lines.append("")
    lines.append("net APR is per unit of ONE leg's notional; unlevered capital is ~2x that.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="funding-arb")
    p.add_argument("--hold-days", type=float, default=DEFAULT_HOLD_DAYS)
    p.add_argument("--min-oi", type=float, default=MIN_OI_USD)
    p.add_argument("--max-age", type=float, default=MAX_AGE_S,
                   help="exclude a venue whose payload is older than this many seconds")
    p.add_argument("--include-rwa", action="store_true")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--json", action="store_true")
    p.add_argument("--no-snapshot", action="store_true")
    p.add_argument("--snapshot-root", default=".")
    args = p.parse_args(argv)

    quotes, references, failed = collect(ADAPTERS(), strict=not args.json)

    quotes, stale = drop_stale(quotes, now=time.time(), max_age_s=args.max_age)
    if stale:
        # named, not silently omitted
        print(f"stale (>{args.max_age:g}s), excluded: {', '.join(stale)}", file=sys.stderr)
        failed.extend(stale)

    if not quotes:
        print("error: no venue returned usable data", file=sys.stderr)
        return 2

    quotes = apply_class_map(quotes, build_class_map(quotes))

    try:
        report = calibrate(quotes, references)
    except CalibrationError as exc:
        print(str(exc), file=sys.stderr)
        return 3

    ranked = rank(
        enumerate_pairs(quotes),
        hold_days=args.hold_days,
        min_oi_usd=args.min_oi,
        now_ms=int(time.time() * 1000),
        include_rwa=args.include_rwa,
    )

    run_id = uuid.uuid4().hex[:12]
    if not args.no_snapshot:
        append_snapshot(ranked, run_id=run_id, root=pathlib.Path(args.snapshot_root))

    if args.json:
        print(json.dumps({
            "run_id": run_id,
            "failed_venues": failed,
            "calibration": {
                "ok": report.ok,
                "hl_cross_ratio": report.hl_cross_ratio,
                "binance_anchor": report.binance_anchor,
                "ratios": report.ratios,
            },
            "rows": [row_to_record(r, run_id) for r in ranked],
        }, indent=2))
    else:
        if failed:
            print(f"degraded: {', '.join(failed)} unavailable\n", file=sys.stderr)
        print(_fmt_table(ranked, args.limit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

`README.md`:
```markdown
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

## Reading the output

`NET%` is per unit of **one leg's** notional. Unlevered you post margin on both
venues, so return on deployed capital is roughly half the figure shown.

Tags: `MIRRORED` venues structurally pegged · `ZERO_LEG` one leg exactly zero,
possibly uninitialized · `TIMING` breakeven shorter than the slow leg's settlement
interval · `SUSPECT` spread above 500% APR · `THIN` a leg below the OI floor.

Known limitation: the cost model assumes fills at the touch. The OI floor is a
liquidity proxy, not a depth model, so the widest spreads are the least trustworthy.
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_cli.py -v`
Expected: PASS, 4 passed

Run: `python3 -m pytest -v`
Expected: PASS, all offline tests green, live test deselected

Run: `python3 -m pytest -m live -v`
Expected: PASS, 1 passed (requires network)

Run: `python3 -m funding_arb.cli --limit 10`
Expected: a ranked table

- [ ] **Step 5: Commit**

```bash
git add pytest.ini funding_arb README.md tests
git commit -m "feat: CLI with venue degradation, JSON output and live smoke test"
```

---

## Verification

Full suite plus a real run:

```bash
python3 -m pytest -v                      # offline
python3 -m pytest -m live -v              # network
python3 -m funding_arb.cli --limit 15
python3 -m funding_arb.cli --json | head -40
```

Expected end state: ~60 offline tests passing, the live smoke test confirming all four
venues fetch and calibrate, and a ranked table whose top rows carry plausible breakeven
holds. Against data captured 2026-09-14 roughly 177 pairs cleared the OI gate with 76
net-positive at a 7-day hold; the exact counts move with the market.

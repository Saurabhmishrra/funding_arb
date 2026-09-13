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

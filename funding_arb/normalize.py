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

# Tickers that read as RWA when the venue gives us no name at all. Consulted ONLY
# as a no-name fallback: a name is stronger evidence than a ticker, and Variational
# lists the memecoin SPX6900 under ticker SPX.
RWA_DENYLIST = {"SPX", "NATGAS", "GOLD", "OIL"}
# Exact product names observed in the metadata; avoid ticker-only identity guesses.
RWA_EXACT_NAMES = {"openai", "anthropic", "jpmorgan chase & co.", "novo nordisk a/s"}

_CORP = re.compile(
    r"(?:\b(?:Corporation|Corp|Incorporated|Inc|Ltd|Limited|PLC|AG|Holdings|Group|"
    r"Company|Technologies|Therapeutics|Pharmaceuticals)\b|N\.V\.|S\.A\.)",
    re.IGNORECASE,
)

# Fund issuers and index families. Anchored on the issuer or the product wrapper,
# never on a bare asset word, because the bare words are all real crypto on these
# venues: PAX Gold, Tether Gold, Adventure Gold, Yield Guild Games, Trust Wallet,
# Yield Basis, Giggle Fund. "Fund", "Trust", "Gold" and "Index" alone are therefore
# NOT triggers. Bull/Bear leverage is matched in both word orders because
# Variational spells it "Bull 3X", not "3X Bull".
_RWA_ISSUER = (r"Direxion|iShares|ProShares|Invesco|SPDR|KraneShares|Sprott|"
               r"Roundhill|State Street")
_RWA_INDEX = (r"S&P|MSCI|Russell \d{3,4}|Dow Jones|Nasdaq[- ]?100|FTSE|Nikkei|"
              r"EURO STOXX")
_RWA_NAME = re.compile(
    r"\bETF\b"
    r"|\b(?:" + _RWA_ISSUER + r")\b"
    r"|\b(?:" + _RWA_INDEX + r")\b"
    r"|^Swap on "
    r"|\b(?:Bull|Bear) ?\d+X\b"
    r"|\b\d+X ?(?:Bull|Bear)\b",
    re.IGNORECASE,
)

# Commodities listed under their bare name. Matched WHOLE-NAME only: "Gold" is the
# metal, "PAX Gold" is a token. "Gas" alone is the Ontology/NEO token, so only the
# explicit "Natural Gas" spelling counts as the commodity.
_RWA_COMMODITY = re.compile(
    r"^(?:Gold|Silver|Copper|Platinum|Palladium|Natural Gas|Brent Oil|"
    r"Brent Crude Oil|WTI Crude Oil|Crude Oil)$",
    re.IGNORECASE,
)


def canon_symbol(venue_symbol: str) -> tuple[str, int]:
    """Return (canonical base asset, contract multiplier)."""
    s = venue_symbol.strip()
    s = s.split("/")[0].split("-")[0]
    if s in K_ALIASES:
        return K_ALIASES[s]
    m = _NUM_PREFIX.match(s)
    if m:
        return m.group(2).upper(), int(m.group(1))
    return s.upper(), 1


def classify_from_name(base: str, name: str | None) -> str:
    """crypto | rwa | unknown. Fails closed: no name means unknown, not crypto.

    The NAME wins whenever there is one. The ticker denylist is a fallback for
    nameless listings only — ticker collisions are real (Variational's SPX is the
    SPX6900 memecoin, not the index), and a name is the stronger evidence.
    """
    if name:
        if (name.strip().lower() in RWA_EXACT_NAMES or _CORP.search(name)
                or _RWA_NAME.search(name) or _RWA_COMMODITY.match(name.strip())):
            return "rwa"
        return "crypto"
    return "rwa" if base.upper() in RWA_DENYLIST else "unknown"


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

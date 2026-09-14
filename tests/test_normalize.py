from __future__ import annotations
import dataclasses
import pytest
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

def test_index_and_commodity_names_classify_as_rwa():
    # these are caught by the NAME taxonomy, not by the ticker denylist
    assert classify_from_name("SPX", "S&P 500 Index") == "rwa"
    assert classify_from_name("NATGAS", "Natural Gas") == "rwa"

def test_name_beats_ticker_denylist():
    """SPX the ticker is on the denylist, but Variational's SPX is the SPX6900
    memecoin. A name is stronger evidence than a ticker, so the name wins."""
    assert classify_from_name("SPX", "SPX6900") == "crypto"

def test_denylist_applies_only_when_there_is_no_name():
    assert classify_from_name("GOLD", None) == "rwa"
    assert classify_from_name("SPX", None) == "rwa"

# Real names off the committed Variational fixture. Both directions are asserted:
# without the crypto half, any broadening of the RWA regex silently eats real coins.
RWA_NAMES = [
    ("SOXL", "Direxion Daily Semiconductor Bull 3X ETF"),
    ("QQQ", "Invesco QQQ Trust, Series 1"),
    ("BZ", "Brent Oil"),
    ("IWM", "iShares Russell 2000 ETF"),
    ("US500", "State Street SPDR S&P 500 ETF Trust"),
    ("XLE", "State Street Energy Select Sector SPDR ETF"),
    ("UVXY", "ProShares - Ultra VIX Short-Term Futures ETF"),
    ("URNM", "Sprott Uranium Miners ETF"),
    ("KSTR", "KraneShares SSE STAR Market 50 Index ETF"),
    ("DRAM", "Roundhill Memory ETF"),
    ("SPCX", "SPAC and New Issue ETF"),
    ("EWJ", "iShares MSCI Japan ETF"),
    ("CL", "WTI Crude Oil"),
    ("XAU", "Gold"),
    ("XAG", "Silver"),
    ("XPT", "Platinum"),
    ("XPD", "Palladium"),
    ("COPPER", "Copper"),
    ("USOILP", "Swap on WTI Crude Oil"),
    ("XAUS", "Swap on Gold Spot"),
    ("US500S", "Swap on US 500"),
    ("TMF", "Direxion Daily 20+ Year Treasury Bull 3X ETF"),
    ("MSTR", "Strategy Inc"),
    ("CRCL", "Circle Internet Group"),
]

CRYPTO_NAMES = [
    ("SPX", "SPX6900"),
    ("PAXG", "PAX Gold"),
    ("XAUT", "Tether Gold"),
    ("AGLD", "Adventure Gold"),
    ("TWT", "Trust Wallet"),
    ("YGG", "Yield Guild Games"),
    ("YB", "Yield Basis"),
    ("GIGGLE", "Giggle Fund"),
    ("VVV", "Venice Token"),
    ("GAS", "Gas"),
    ("ONG", "Ontology Gas"),
    ("GWEI", "ETHGas"),
    ("TA", "Trusta AI"),
    ("F", "SynFutures"),
    ("BTC", "Bitcoin"),
]

@pytest.mark.parametrize("base,name", RWA_NAMES)
def test_real_rwa_listings_classify_as_rwa(base, name):
    assert classify_from_name(base, name) == "rwa"

@pytest.mark.parametrize("base,name", CRYPTO_NAMES)
def test_real_crypto_listings_are_not_eaten_by_the_rwa_regex(base, name):
    assert classify_from_name(base, name) == "crypto"

def test_every_rwa_name_on_the_fixture_is_caught(variational_raw):
    """Scope check against the whole committed payload, not a handful of samples."""
    tickers = {l["ticker"]: l.get("name") for l in variational_raw["listings"]}
    leaked = [t for t, n in tickers.items()
              if t in {b for b, _ in RWA_NAMES} and classify_from_name(t, n) != "rwa"]
    assert leaked == []

def test_no_rwa_row_passes_the_default_gates(hl_raw, lighter_funding_raw,
                                             lighter_books_raw, variational_raw,
                                             risex_raw):
    """End-to-end: RWA must not reach a tradeable row on the committed fixtures.

    Before the classification fix, 10 of 65 passing rows were RWA and the top live
    row was Brent Oil.
    """
    from funding_arb.venues.hyperliquid import HyperliquidAdapter
    from funding_arb.venues.lighter import LighterAdapter
    from funding_arb.venues.variational import VariationalAdapter
    from funding_arb.venues.risex import RisexAdapter
    from funding_arb.pairs import enumerate_pairs
    from funding_arb.rank import rank

    quotes = (HyperliquidAdapter().parse(hl_raw, now=0.0)
              + LighterAdapter().parse(lighter_funding_raw, lighter_books_raw, now=0.0)
              + VariationalAdapter().parse(variational_raw, now=0.0)
              + RisexAdapter().parse(risex_raw, now=0.0))
    quotes = apply_class_map(quotes, build_class_map(quotes))
    passing = [r for r in rank(enumerate_pairs(quotes), now_ms=0) if r.passes]

    assert passing, "fixture should still produce tradeable crypto rows"
    known_rwa = {"QQQ", "SOXL", "BZ", "IWM", "US500", "XLE", "XBI", "UVXY", "TMF",
                 "TZA", "SOXS", "URNM", "KSTR", "DRAM", "SPCX", "EWJ", "EWY", "EWZ",
                 "EWT", "CL", "XAU", "XAG", "XPT", "XPD", "COPPER", "SPY", "KORU",
                 "MSTR", "TSLA", "INTC", "MU", "CRCL", "SNDK", "NFLX", "NATGAS"}
    assert [r.row.base for r in passing if r.row.base in known_rwa] == []
    assert all(r.row.short_quote.asset_class == "crypto"
               and r.row.long_quote.asset_class == "crypto" for r in passing)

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

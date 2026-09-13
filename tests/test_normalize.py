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

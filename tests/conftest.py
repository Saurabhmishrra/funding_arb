from __future__ import annotations

import json
import pathlib
import pytest

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def _load(name):
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture(scope="session")
def hl_raw():
    return _load("hyperliquid_meta.json")


@pytest.fixture(scope="session")
def lighter_funding_raw():
    return _load("lighter_funding.json")


@pytest.fixture(scope="session")
def lighter_books_raw():
    return _load("lighter_orderbooks.json")


@pytest.fixture(scope="session")
def variational_raw():
    return _load("variational_stats.json")


@pytest.fixture(scope="session")
def risex_raw():
    return _load("risex_markets.json")

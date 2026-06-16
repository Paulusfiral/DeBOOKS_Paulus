import os

# Disable blockchain/network-dependent imports during tests to avoid
# importing heavy/incompatible packages (web3, parsimonious) on CI/Python 3.12
os.environ.setdefault("DISABLE_BLOCKCHAIN", "1")
# Skip automatic DB initialization in `app.py` during tests so tests can
# configure an in-memory SQLite DB first.
os.environ.setdefault("SKIP_DB_INIT", "1")
# Ensure tests use in-memory SQLite to avoid contacting external Postgres
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

import pytest


@pytest.fixture(autouse=True)
def disable_blockchain_env(monkeypatch):
    # Ensure the env var is present for the duration of each test
    monkeypatch.setenv("DISABLE_BLOCKCHAIN", "1")
    monkeypatch.setenv("SKIP_DB_INIT", "1")
    yield

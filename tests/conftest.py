"""Shared pytest fixtures for the Finance MCP Suite test suite."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from shared import data_store


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    """Redirect the data store to a temp DB for every test.

    Ensures every test starts with a clean, fully-seeded database and
    never touches the real ``finance_data.db`` on disk.
    """
    monkeypatch.setattr(data_store, "DB_PATH", tmp_path / "test.db")
    data_store.reset_db()
    yield

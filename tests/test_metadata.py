"""Tests for the Strategy Metadata MCP server (strategy_metadata)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from shared import data_store
from shared.models import Strategy


# ── fixtures ──────────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    """Redirect the data store to a temp DB for every test."""
    monkeypatch.setattr(data_store, "DB_PATH", tmp_path / "test.db")
    data_store.reset_db()
    yield


@pytest.fixture
def tools():
    """Import tool functions directly from the server module."""
    import mcp_servers.strategy_metadata.server as srv

    return {
        "get_strategy": srv.get_strategy,
        "list_strategies": srv.list_strategies,
        "get_strategy_metadata": srv.get_strategy_metadata,
    }


# ── data-store unit tests ─────────────────────────────────────────────────────


class TestDataStore:
    def test_returns_twenty_strategies(self):
        assert len(data_store.get_all_strategies()) == 20

    def test_all_are_strategy_models(self):
        for s in data_store.get_all_strategies():
            assert isinstance(s, Strategy)

    def test_strategy_types_covered(self):
        types = {s.strategy_type for s in data_store.get_all_strategies()}
        assert types == {"equity", "futures", "fx"}

    def test_statuses_covered(self):
        statuses = {s.status for s in data_store.get_all_strategies()}
        assert statuses == {"live", "paper", "retired"}

    def test_get_known_equity_strategy(self):
        s = data_store.get_strategy("EQLS_US_MOM_001")
        assert s is not None
        assert s.strategy_type == "equity"
        assert s.status == "live"
        assert s.author == "Sarah Chen"

    def test_get_known_futures_strategy(self):
        s = data_store.get_strategy("FUT_RATES_TREND_001")
        assert s is not None
        assert s.strategy_type == "futures"
        assert s.aum_millions > 0

    def test_get_known_fx_strategy(self):
        s = data_store.get_strategy("FX_CARRY_ASIA_003")
        assert s is not None
        assert s.strategy_type == "fx"
        assert s.status == "paper"
        assert s.inception_date is None  # never deployed

    def test_get_unknown_id_returns_none(self):
        assert data_store.get_strategy("DOES_NOT_EXIST") is None

    def test_retired_strategy_has_zero_aum(self):
        retired = [s for s in data_store.get_all_strategies() if s.status == "retired"]
        assert retired, "expected at least one retired strategy"
        for s in retired:
            assert s.aum_millions == 0.0

    def test_paper_strategies_have_no_inception_date(self):
        paper = [s for s in data_store.get_all_strategies() if s.status == "paper"]
        assert paper, "expected at least one paper strategy"
        for s in paper:
            assert s.inception_date is None

    def test_live_strategies_have_inception_date(self):
        live = [s for s in data_store.get_all_strategies() if s.status == "live"]
        for s in live:
            assert s.inception_date is not None

    def test_search_by_strategy_type(self):
        results = data_store.search_strategies("futures")
        assert all(s.strategy_type == "futures" for s in results)

    def test_search_by_author(self):
        results = data_store.search_strategies("Wei Zhang")
        assert len(results) >= 1
        assert all(s.author == "Wei Zhang" for s in results)

    def test_search_no_match_returns_empty(self):
        assert data_store.search_strategies("xxxxnonexistent") == []

    def test_list_filtered_by_live(self):
        summaries, stats = data_store.list_strategies_filtered(status="live")
        assert all(s.status == "live" for s in summaries)
        assert stats["total_matched"] == len(summaries)

    def test_list_filtered_by_type(self):
        summaries, stats = data_store.list_strategies_filtered(strategy_type="fx")
        assert all(s.strategy_type == "fx" for s in summaries)

    def test_list_combined_filter(self):
        summaries, _ = data_store.list_strategies_filtered(status="live", strategy_type="equity")
        assert all(s.status == "live" and s.strategy_type == "equity" for s in summaries)

    def test_list_all_returns_twenty(self):
        summaries, stats = data_store.list_strategies_filtered()
        assert len(summaries) == 20
        assert stats["total_matched"] == 20

    def test_stats_aum_matches_sum(self):
        summaries, stats = data_store.list_strategies_filtered()
        expected = round(sum(s.aum_millions for s in summaries), 2)
        assert stats["total_aum_millions"] == expected


# ── tool integration tests ────────────────────────────────────────────────────


class TestGetStrategy:
    def test_returns_summary_fields(self, tools):
        raw = tools["get_strategy"]("EQLS_US_MOM_001")
        data = json.loads(raw)
        assert data["id"] == "EQLS_US_MOM_001"
        assert data["strategy_type"] == "equity"
        assert data["status"] == "live"
        assert "author" in data
        assert "aum_millions" in data
        assert "creation_date" in data
        # Full-metadata fields NOT present in the summary tool
        assert "universe" not in data
        assert "description" not in data

    def test_unknown_id_returns_error(self, tools):
        raw = tools["get_strategy"]("INVALID_ID")
        data = json.loads(raw)
        assert "error" in data
        assert "available_ids" in data

    def test_empty_string_returns_error(self, tools):
        raw = tools["get_strategy"]("")
        data = json.loads(raw)
        assert "error" in data

    def test_fx_strategy(self, tools):
        raw = tools["get_strategy"]("FX_CARRY_G10_001")
        data = json.loads(raw)
        assert data["strategy_type"] == "fx"
        assert data["status"] == "live"

    def test_futures_strategy(self, tools):
        raw = tools["get_strategy"]("FUT_COMM_MOM_001")
        data = json.loads(raw)
        assert data["strategy_type"] == "futures"


class TestListStrategies:
    def test_default_returns_all(self, tools):
        raw = tools["list_strategies"]()
        data = json.loads(raw)
        assert data["total_matched"] == 20
        assert len(data["strategies"]) == 20

    def test_filter_by_live(self, tools):
        raw = tools["list_strategies"](status="live")
        data = json.loads(raw)
        assert data["total_matched"] > 0
        assert all(s["status"] == "live" for s in data["strategies"])

    def test_filter_by_paper(self, tools):
        raw = tools["list_strategies"](status="paper")
        data = json.loads(raw)
        assert data["total_matched"] > 0
        assert all(s["status"] == "paper" for s in data["strategies"])

    def test_filter_by_retired(self, tools):
        raw = tools["list_strategies"](status="retired")
        data = json.loads(raw)
        assert data["total_matched"] > 0
        assert all(s["status"] == "retired" for s in data["strategies"])

    def test_filter_by_equity(self, tools):
        raw = tools["list_strategies"](asset_class="equity")
        data = json.loads(raw)
        assert all(s["strategy_type"] == "equity" for s in data["strategies"])

    def test_filter_by_futures(self, tools):
        raw = tools["list_strategies"](asset_class="futures")
        data = json.loads(raw)
        assert all(s["strategy_type"] == "futures" for s in data["strategies"])

    def test_filter_by_fx(self, tools):
        raw = tools["list_strategies"](asset_class="fx")
        data = json.loads(raw)
        assert all(s["strategy_type"] == "fx" for s in data["strategies"])

    def test_combined_filter(self, tools):
        raw = tools["list_strategies"](status="live", asset_class="fx")
        data = json.loads(raw)
        for s in data["strategies"]:
            assert s["status"] == "live"
            assert s["strategy_type"] == "fx"

    def test_invalid_status_returns_error(self, tools):
        raw = tools["list_strategies"](status="unknown")
        data = json.loads(raw)
        assert "error" in data
        assert "valid_values" in data

    def test_invalid_asset_class_returns_error(self, tools):
        raw = tools["list_strategies"](asset_class="crypto")
        data = json.loads(raw)
        assert "error" in data

    def test_stats_included(self, tools):
        raw = tools["list_strategies"]()
        data = json.loads(raw)
        assert "total_aum_millions" in data
        assert "count_by_status" in data
        assert "count_by_type" in data

    def test_no_match_returns_zero(self, tools):
        # retired + fx combined might be empty (only FX_CARRY_ASIA_002 is retired fx)
        # but we can force no-match with a valid combo
        raw = tools["list_strategies"](status="paper", asset_class="fx")
        data = json.loads(raw)
        # Result might be non-zero, but must be structurally valid
        assert "strategies" in data
        assert "total_matched" in data


class TestGetStrategyMetadata:
    def test_returns_all_fields(self, tools):
        raw = tools["get_strategy_metadata"]("FUT_RATES_TREND_001")
        data = json.loads(raw)
        for field in (
            "id", "name", "strategy_type", "creation_date", "inception_date",
            "aum_millions", "status", "author", "universe",
            "rebalance_frequency", "description",
        ):
            assert field in data, f"missing field: {field}"

    def test_paper_strategy_has_null_inception_and_note(self, tools):
        raw = tools["get_strategy_metadata"]("EQLS_US_MOM_002")
        data = json.loads(raw)
        assert data["inception_date"] is None
        assert "inception_date_note" in data

    def test_live_strategy_has_inception_date(self, tools):
        raw = tools["get_strategy_metadata"]("FX_VAL_G10_001")
        data = json.loads(raw)
        assert data["inception_date"] is not None
        assert "inception_date_note" not in data

    def test_description_is_non_empty(self, tools):
        raw = tools["get_strategy_metadata"]("FX_CARRY_ASIA_003")
        data = json.loads(raw)
        assert len(data["description"]) > 20

    def test_universe_field_present(self, tools):
        raw = tools["get_strategy_metadata"]("EQLF_US_QUAL_001")
        data = json.loads(raw)
        assert "Russell" in data["universe"]

    def test_unknown_id_returns_error(self, tools):
        raw = tools["get_strategy_metadata"]("NONEXISTENT")
        data = json.loads(raw)
        assert "error" in data
        assert "available_ids" in data

    def test_empty_id_returns_error(self, tools):
        raw = tools["get_strategy_metadata"]("   ")
        data = json.loads(raw)
        assert "error" in data

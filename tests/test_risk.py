"""Tests for the Risk Attribution MCP server.

Three layers:
  1. Data-store unit tests  — verify seeded risk snapshots are well-formed
  2. Tool integration tests — call server tools directly and verify JSON output
  3. Error path tests       — unknown strategy, unknown factor, bad snapshot date
"""
from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from shared import data_store
from shared.models import RiskAttribution

KNOWN_ID = "EQLS_US_MOM_001"
FX_ID    = "FX_CARRY_G10_001"
FUT_ID   = "FUT_RATES_TREND_001"

RISK_FACTORS = ["market_beta", "sector_rotation", "rates_duration", "fx_exposure", "credit_spread"]


# ── fixtures ──────────────────────────────────────────────────────────────────


@pytest.fixture
def tools():
    import mcp_servers.risk_attribution.server as srv
    return {
        "get_risk_attribution": srv.get_risk_attribution,
        "get_factor_exposure":  srv.get_factor_exposure,
        "compare_risk":         srv.compare_risk,
        "list_risk_factors":    srv.list_risk_factors,
    }


# ── data-store unit tests ─────────────────────────────────────────────────────


class TestDataStoreRisk:
    def test_every_strategy_has_snapshots(self):
        for s in data_store.get_all_strategies():
            ra = data_store.get_risk_attribution(s.id)
            assert ra is not None, f"no snapshot for {s.id}"

    def test_returns_risk_attribution_model(self):
        ra = data_store.get_risk_attribution(KNOWN_ID)
        assert isinstance(ra, RiskAttribution)

    def test_snapshot_has_all_five_factors(self):
        ra = data_store.get_risk_attribution(KNOWN_ID)
        for factor in RISK_FACTORS:
            assert factor in ra.factor_contributions, f"missing factor: {factor}"

    def test_factor_contributions_are_positive(self):
        ra = data_store.get_risk_attribution(KNOWN_ID)
        for factor, value in ra.factor_contributions.items():
            assert value >= 0, f"{factor} contribution is negative: {value}"

    def test_total_risk_is_positive(self):
        ra = data_store.get_risk_attribution(KNOWN_ID)
        assert ra.total_risk > 0

    def test_factor_contributions_plus_residual_approximate_total(self):
        ra = data_store.get_risk_attribution(KNOWN_ID)
        factor_sum = sum(ra.factor_contributions.values())
        # Seeded as 85 % factor + residual; sum should be close to total_risk
        assert abs((factor_sum + ra.residual_risk) - ra.total_risk) < 0.01

    def test_twenty_four_monthly_snapshots_per_strategy(self):
        """_seed_risk generates 24 snapshots (m=0..23) per strategy."""
        for s in data_store.get_all_strategies():
            count = 0
            for m in range(24):
                snap = date(2026, 4, 1) - timedelta(days=30 * m)
                ra = data_store.get_risk_attribution(s.id, snap)
                if ra is not None:
                    count += 1
            assert count == 24, f"{s.id} has {count}/24 snapshots"

    def test_specific_snapshot_date_returned(self):
        snap = date(2026, 1, 1)   # date(2026,4,1) - 90 days
        ra = data_store.get_risk_attribution(KNOWN_ID, snap)
        assert ra is not None
        assert ra.date == snap

    def test_unknown_strategy_returns_none(self):
        assert data_store.get_risk_attribution("DOES_NOT_EXIST") is None

    def test_missing_snapshot_date_returns_none(self):
        assert data_store.get_risk_attribution(KNOWN_ID, date(1999, 1, 1)) is None

    def test_latest_snapshot_is_most_recent(self):
        ra = data_store.get_risk_attribution(KNOWN_ID)
        # Seeded snapshots: m=0 → date(2026,4,1)
        assert ra.date == date(2026, 4, 1)

    def test_get_factor_exposure_returns_all_strategies(self):
        exposures = data_store.get_factor_exposure("market_beta")
        assert len(exposures) == 20

    def test_get_factor_exposure_sorted_descending(self):
        exposures = data_store.get_factor_exposure("sector_rotation")
        contribs = [e["contribution"] for e in exposures]
        assert contribs == sorted(contribs, reverse=True)

    def test_get_factor_exposure_has_required_keys(self):
        exposures = data_store.get_factor_exposure("fx_exposure")
        for e in exposures:
            assert "strategy_id" in e
            assert "strategy_name" in e
            assert "contribution" in e
            assert "as_of" in e


# ── tool: get_risk_attribution ────────────────────────────────────────────────


class TestGetRiskAttribution:
    def test_returns_valid_json(self, tools):
        raw = tools["get_risk_attribution"](KNOWN_ID)
        data = json.loads(raw)
        assert "error" not in data

    def test_has_all_required_fields(self, tools):
        raw = tools["get_risk_attribution"](KNOWN_ID)
        data = json.loads(raw)
        for field in ("strategy_id", "date", "total_risk", "factor_contributions", "residual_risk"):
            assert field in data, f"missing field: {field}"

    def test_strategy_id_matches(self, tools):
        raw = tools["get_risk_attribution"](KNOWN_ID)
        data = json.loads(raw)
        assert data["strategy_id"] == KNOWN_ID

    def test_factor_contributions_is_dict(self, tools):
        raw = tools["get_risk_attribution"](KNOWN_ID)
        data = json.loads(raw)
        assert isinstance(data["factor_contributions"], dict)
        assert len(data["factor_contributions"]) == 5

    def test_with_explicit_snapshot_date(self, tools):
        snap = "2026-01-01"
        raw = tools["get_risk_attribution"](KNOWN_ID, snapshot_date=snap)
        data = json.loads(raw)
        assert data["date"] == snap

    def test_fx_strategy(self, tools):
        raw = tools["get_risk_attribution"](FX_ID)
        data = json.loads(raw)
        assert data["strategy_id"] == FX_ID
        assert data["total_risk"] > 0

    def test_futures_strategy(self, tools):
        raw = tools["get_risk_attribution"](FUT_ID)
        data = json.loads(raw)
        assert data["strategy_id"] == FUT_ID

    def test_unknown_strategy_returns_error(self, tools):
        raw = tools["get_risk_attribution"]("NONEXISTENT")
        data = json.loads(raw)
        assert "error" in data

    def test_missing_snapshot_date_returns_error(self, tools):
        raw = tools["get_risk_attribution"](KNOWN_ID, snapshot_date="1999-01-01")
        data = json.loads(raw)
        assert "error" in data

    def test_total_risk_in_realistic_range(self, tools):
        raw = tools["get_risk_attribution"](KNOWN_ID)
        data = json.loads(raw)
        # Seeded with rng.uniform(4.0, 18.0)
        assert 3.0 <= data["total_risk"] <= 20.0


# ── tool: get_factor_exposure ─────────────────────────────────────────────────


class TestGetFactorExposure:
    def test_valid_factor_returns_exposures(self, tools):
        raw = tools["get_factor_exposure"]("market_beta")
        data = json.loads(raw)
        assert "error" not in data
        assert data["factor"] == "market_beta"
        assert data["strategy_count"] == 20
        assert len(data["exposures"]) == 20

    def test_sorted_descending(self, tools):
        raw = tools["get_factor_exposure"]("rates_duration")
        data = json.loads(raw)
        contribs = [e["contribution"] for e in data["exposures"]]
        assert contribs == sorted(contribs, reverse=True)

    def test_each_factor(self, tools):
        for factor in RISK_FACTORS:
            raw = tools["get_factor_exposure"](factor)
            data = json.loads(raw)
            assert "error" not in data, f"error for factor {factor}: {data['error']}"
            assert data["factor"] == factor

    def test_unknown_factor_returns_error(self, tools):
        raw = tools["get_factor_exposure"]("volatility_surface")
        data = json.loads(raw)
        assert "error" in data
        assert "available_factors" in data

    def test_exposure_entry_has_required_keys(self, tools):
        raw = tools["get_factor_exposure"]("credit_spread")
        data = json.loads(raw)
        for entry in data["exposures"]:
            assert "strategy_id" in entry
            assert "strategy_name" in entry
            assert "contribution" in entry
            assert "as_of" in entry


# ── tool: compare_risk ────────────────────────────────────────────────────────


class TestCompareRisk:
    def test_returns_both_strategies(self, tools):
        raw = tools["compare_risk"](KNOWN_ID, FX_ID)
        data = json.loads(raw)
        assert KNOWN_ID in data
        assert FX_ID in data

    def test_each_entry_has_risk_fields(self, tools):
        raw = tools["compare_risk"](KNOWN_ID, FUT_ID)
        data = json.loads(raw)
        for sid in (KNOWN_ID, FUT_ID):
            entry = data[sid]
            assert "total_risk" in entry
            assert "factor_contributions" in entry
            assert "residual_risk" in entry
            assert "as_of" in entry

    def test_unknown_strategy_shows_error_key(self, tools):
        raw = tools["compare_risk"](KNOWN_ID, "GHOST_STRATEGY")
        data = json.loads(raw)
        assert "error" in data["GHOST_STRATEGY"]
        assert "total_risk" in data[KNOWN_ID]   # known one still works

    def test_both_unknown_strategies(self, tools):
        raw = tools["compare_risk"]("GHOST_A", "GHOST_B")
        data = json.loads(raw)
        assert "error" in data["GHOST_A"]
        assert "error" in data["GHOST_B"]


# ── tool: list_risk_factors ───────────────────────────────────────────────────


class TestListRiskFactors:
    def test_returns_five_factors(self, tools):
        raw = tools["list_risk_factors"]()
        data = json.loads(raw)
        assert len(data["factors"]) == 5

    def test_all_expected_factors_present(self, tools):
        raw = tools["list_risk_factors"]()
        data = json.loads(raw)
        for factor in RISK_FACTORS:
            assert factor in data["factors"]

    def test_includes_explanatory_note(self, tools):
        raw = tools["list_risk_factors"]()
        data = json.loads(raw)
        assert "note" in data
        assert len(data["note"]) > 10

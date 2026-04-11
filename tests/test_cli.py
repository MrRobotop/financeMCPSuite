"""Tests for the finance-mcp CLI (cli/query.py).

Uses Click's CliRunner to invoke commands in-process and patches
``cli.query._fetch`` to return canned JSON responses so no real MCP
subprocesses are spawned during testing.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

sys.path.insert(0, str(Path(__file__).parent.parent))

from cli.query import cli

# ── canned response data ──────────────────────────────────────────────────────

_LIST_RESPONSE = {
    "filters_applied": {"status": "all", "asset_class": "all"},
    "total_matched": 20,
    "total_aum_millions": 3680.0,
    "count_by_status": {"live": 11, "paper": 5, "retired": 4},
    "count_by_type": {"equity": 7, "futures": 7, "fx": 6},
    "strategies": [
        {
            "id": "EQLS_US_MOM_001",
            "name": "US Equity L/S Momentum v1",
            "strategy_type": "equity",
            "creation_date": "2018-06-01",
            "aum_millions": 450.0,
            "status": "live",
            "author": "Sarah Chen",
        },
        {
            "id": "FX_CARRY_G10_001",
            "name": "G10 FX Carry",
            "strategy_type": "fx",
            "creation_date": "2017-04-03",
            "aum_millions": 610.0,
            "status": "live",
            "author": "Carlos Mendes",
        },
    ],
}

_STRATEGY_RESPONSE = {
    "id": "EQLS_US_MOM_001",
    "name": "US Equity L/S Momentum v1",
    "strategy_type": "equity",
    "creation_date": "2018-06-01",
    "inception_date": "2019-01-15",
    "aum_millions": 450.0,
    "status": "live",
    "author": "Sarah Chen",
    "universe": "S&P 500 constituents",
    "rebalance_frequency": "weekly",
    "description": "Long/short large-cap US equity strategy.",
}

_PNL_RESPONSE = {
    "strategy_id": "EQLS_US_MOM_001",
    "start_date": "2026-03-01",
    "end_date": "2026-04-08",
    "trading_days": 5,
    "total_pnl_usd_mm": 2.3456,
    "records": [
        {"date": "2026-04-04", "return_pct": 0.35, "daily_pnl": 1.575, "cumulative_pnl": 10.5, "nav": 452.1},
        {"date": "2026-04-05", "return_pct": -0.12, "daily_pnl": -0.54, "cumulative_pnl": 9.96, "nav": 451.6},
        {"date": "2026-04-06", "return_pct": 0.48, "daily_pnl": 2.17, "cumulative_pnl": 12.13, "nav": 453.8},
    ],
}

_METRICS_RESPONSE = {
    "strategy_id": "EQLS_US_MOM_001",
    "start_date": "2023-01-02",
    "end_date": "2026-04-08",
    "trading_days": 853,
    "total_return_pct": 45.21,
    "annualised_return_pct": 13.14,
    "annualised_volatility_pct": 12.50,
    "sharpe_ratio": 1.051,
    "sortino_ratio": 1.63,
    "calmar_ratio": 0.749,
    "max_drawdown_pct": -17.55,
    "max_drawdown_duration_days": 145,
    "current_drawdown_pct": -3.21,
    "win_rate_pct": 52.3,
    "avg_win_pct": 0.7834,
    "avg_loss_pct": -0.7012,
    "profit_factor": 1.193,
    "skewness": -0.2312,
    "excess_kurtosis": 1.4451,
}

_RISK_RESPONSE = {
    "strategy_id": "EQLS_US_MOM_001",
    "date": "2026-01-01",
    "total_risk": 14.85,
    "factor_contributions": {
        "market_beta": 2.44,
        "sector_rotation": 3.89,
        "rates_duration": 1.90,
        "fx_exposure": 3.63,
        "credit_spread": 0.76,
    },
    "residual_risk": 2.23,
}

_ERROR_RESPONSE = {"error": "Strategy 'INVALID' not found."}


# ── helpers ───────────────────────────────────────────────────────────────────


def _run(args: list[str], fetch_return=None):
    """Invoke the CLI with a patched _fetch and return the Click Result."""
    runner = CliRunner(mix_stderr=False)
    with patch("cli.query._fetch", return_value=fetch_return or _LIST_RESPONSE):
        return runner.invoke(cli, args, catch_exceptions=False)


# ── --help tests ──────────────────────────────────────────────────────────────


class TestHelp:
    def test_root_help(self):
        runner = CliRunner()
        result = runner.invoke(cli, ["--help"])
        assert result.exit_code == 0
        assert "finance-mcp" in result.output.lower() or "finance" in result.output.lower()

    @pytest.mark.parametrize("cmd", [
        "list-strategies", "get-strategy", "get-pnl", "get-metrics", "get-risk"
    ])
    def test_subcommand_help(self, cmd):
        runner = CliRunner()
        result = runner.invoke(cli, [cmd, "-h"])
        assert result.exit_code == 0
        assert "Usage:" in result.output


# ── list-strategies ───────────────────────────────────────────────────────────


class TestListStrategies:
    def test_renders_strategy_ids(self):
        result = _run(["list-strategies"], fetch_return=_LIST_RESPONSE)
        assert result.exit_code == 0
        assert "EQLS_US_MOM_001" in result.output

    def test_renders_strategy_names(self):
        # Use a wide terminal (env var) so Rich doesn't drop the Name column.
        runner = CliRunner(mix_stderr=False, env={"COLUMNS": "200"})
        with patch("cli.query._fetch", return_value=_LIST_RESPONSE):
            result = runner.invoke(cli, ["list-strategies"], catch_exceptions=False)
        assert "US Equity L/S Momentum v1" in result.output

    def test_shows_aum_total(self):
        result = _run(["list-strategies"], fetch_return=_LIST_RESPONSE)
        assert "3,680" in result.output

    def test_json_flag_produces_valid_json(self):
        runner = CliRunner(mix_stderr=False)
        with patch("cli.query._fetch", return_value=_LIST_RESPONSE):
            result = runner.invoke(cli, ["--json", "list-strategies"], catch_exceptions=False)
        assert result.exit_code == 0
        parsed = json.loads(result.output)
        assert parsed["total_matched"] == 20

    def test_status_filter_passed_to_fetch(self):
        runner = CliRunner(mix_stderr=False)
        captured = {}
        def fake_fetch(module, tool, arguments):
            captured["arguments"] = arguments
            return _LIST_RESPONSE
        with patch("cli.query._fetch", side_effect=fake_fetch):
            runner.invoke(cli, ["list-strategies", "--status", "live"], catch_exceptions=False)
        assert captured["arguments"]["status"] == "live"

    def test_asset_class_filter_passed_to_fetch(self):
        runner = CliRunner(mix_stderr=False)
        captured = {}
        def fake_fetch(module, tool, arguments):
            captured["arguments"] = arguments
            return _LIST_RESPONSE
        with patch("cli.query._fetch", side_effect=fake_fetch):
            runner.invoke(cli, ["list-strategies", "--asset-class", "fx"], catch_exceptions=False)
        assert captured["arguments"]["asset_class"] == "fx"

    def test_invalid_status_rejected_by_click(self):
        runner = CliRunner(mix_stderr=False)
        result = runner.invoke(cli, ["list-strategies", "--status", "invalid"])
        assert result.exit_code != 0

    def test_server_error_exits_nonzero(self):
        runner = CliRunner(mix_stderr=False)
        with patch("cli.query._fetch", return_value=_ERROR_RESPONSE):
            result = runner.invoke(cli, ["list-strategies"])
        assert result.exit_code != 0


# ── get-strategy ──────────────────────────────────────────────────────────────


class TestGetStrategy:
    def test_renders_strategy_id(self):
        result = _run(["get-strategy", "EQLS_US_MOM_001"], fetch_return=_STRATEGY_RESPONSE)
        assert result.exit_code == 0
        assert "EQLS_US_MOM_001" in result.output

    def test_renders_author(self):
        result = _run(["get-strategy", "EQLS_US_MOM_001"], fetch_return=_STRATEGY_RESPONSE)
        assert "Sarah Chen" in result.output

    def test_renders_universe(self):
        result = _run(["get-strategy", "EQLS_US_MOM_001"], fetch_return=_STRATEGY_RESPONSE)
        assert "S&P 500" in result.output

    def test_json_flag_outputs_raw(self):
        runner = CliRunner(mix_stderr=False)
        with patch("cli.query._fetch", return_value=_STRATEGY_RESPONSE):
            result = runner.invoke(cli, ["--json", "get-strategy", "EQLS_US_MOM_001"],
                                   catch_exceptions=False)
        assert result.exit_code == 0
        parsed = json.loads(result.output)
        assert parsed["id"] == "EQLS_US_MOM_001"
        assert parsed["author"] == "Sarah Chen"

    def test_unknown_strategy_exits_nonzero(self):
        runner = CliRunner(mix_stderr=False)
        with patch("cli.query._fetch", return_value=_ERROR_RESPONSE):
            result = runner.invoke(cli, ["get-strategy", "INVALID"])
        assert result.exit_code != 0


# ── get-pnl ───────────────────────────────────────────────────────────────────


class TestGetPnl:
    def test_renders_dates(self):
        result = _run(["get-pnl", "EQLS_US_MOM_001"], fetch_return=_PNL_RESPONSE)
        assert result.exit_code == 0
        assert "2026-04-04" in result.output

    def test_renders_strategy_id_header(self):
        result = _run(["get-pnl", "EQLS_US_MOM_001"], fetch_return=_PNL_RESPONSE)
        assert "EQLS_US_MOM_001" in result.output

    def test_start_end_flags_passed_to_fetch(self):
        runner = CliRunner(mix_stderr=False)
        captured = {}
        def fake_fetch(module, tool, arguments):
            captured["arguments"] = arguments
            return _PNL_RESPONSE
        with patch("cli.query._fetch", side_effect=fake_fetch):
            runner.invoke(cli, ["get-pnl", "EQLS_US_MOM_001",
                                "--start", "2025-01-01", "--end", "2025-06-30"],
                          catch_exceptions=False)
        assert captured["arguments"]["start_date"] == "2025-01-01"
        assert captured["arguments"]["end_date"] == "2025-06-30"

    def test_rows_flag_truncates_display(self):
        # Return 3 records; --rows 2 should show only 2
        result = _run(["get-pnl", "EQLS_US_MOM_001", "--rows", "2"],
                      fetch_return=_PNL_RESPONSE)
        assert result.exit_code == 0
        # "2026-04-06" is the last date, "2026-04-04" is older — only last 2 shown
        assert "2026-04-06" in result.output
        assert "2026-04-04" not in result.output

    def test_rows_zero_shows_all(self):
        result = _run(["get-pnl", "EQLS_US_MOM_001", "--rows", "0"],
                      fetch_return=_PNL_RESPONSE)
        assert result.exit_code == 0
        assert "2026-04-04" in result.output
        assert "2026-04-06" in result.output

    def test_json_flag(self):
        runner = CliRunner(mix_stderr=False)
        with patch("cli.query._fetch", return_value=_PNL_RESPONSE):
            result = runner.invoke(cli, ["--json", "get-pnl", "EQLS_US_MOM_001"],
                                   catch_exceptions=False)
        assert result.exit_code == 0
        parsed = json.loads(result.output)
        assert parsed["strategy_id"] == "EQLS_US_MOM_001"
        assert len(parsed["records"]) == 3

    def test_server_error_exits_nonzero(self):
        runner = CliRunner(mix_stderr=False)
        with patch("cli.query._fetch", return_value=_ERROR_RESPONSE):
            result = runner.invoke(cli, ["get-pnl", "INVALID"])
        assert result.exit_code != 0


# ── get-metrics ───────────────────────────────────────────────────────────────


class TestGetMetrics:
    def test_renders_strategy_id(self):
        result = _run(["get-metrics", "EQLS_US_MOM_001"], fetch_return=_METRICS_RESPONSE)
        assert result.exit_code == 0
        assert "EQLS_US_MOM_001" in result.output

    def test_renders_sharpe_ratio(self):
        result = _run(["get-metrics", "EQLS_US_MOM_001"], fetch_return=_METRICS_RESPONSE)
        assert "1.051" in result.output

    def test_renders_max_drawdown(self):
        result = _run(["get-metrics", "EQLS_US_MOM_001"], fetch_return=_METRICS_RESPONSE)
        assert "17.550" in result.output or "-17.55" in result.output

    def test_rf_flag_passed_to_fetch(self):
        runner = CliRunner(mix_stderr=False)
        captured = {}
        def fake_fetch(module, tool, arguments):
            captured["arguments"] = arguments
            return _METRICS_RESPONSE
        with patch("cli.query._fetch", side_effect=fake_fetch):
            runner.invoke(cli, ["get-metrics", "EQLS_US_MOM_001", "--rf", "0.05"],
                          catch_exceptions=False)
        assert abs(captured["arguments"]["risk_free_rate"] - 0.05) < 1e-9

    def test_date_range_flags_passed_to_fetch(self):
        runner = CliRunner(mix_stderr=False)
        captured = {}
        def fake_fetch(module, tool, arguments):
            captured["arguments"] = arguments
            return _METRICS_RESPONSE
        with patch("cli.query._fetch", side_effect=fake_fetch):
            runner.invoke(cli, ["get-metrics", "EQLS_US_MOM_001",
                                "--start", "2025-01-01", "--end", "2025-12-31"],
                          catch_exceptions=False)
        assert captured["arguments"]["start_date"] == "2025-01-01"
        assert captured["arguments"]["end_date"] == "2025-12-31"

    def test_json_flag(self):
        runner = CliRunner(mix_stderr=False)
        with patch("cli.query._fetch", return_value=_METRICS_RESPONSE):
            result = runner.invoke(cli, ["--json", "get-metrics", "EQLS_US_MOM_001"],
                                   catch_exceptions=False)
        assert result.exit_code == 0
        parsed = json.loads(result.output)
        assert parsed["sharpe_ratio"] == 1.051

    def test_server_error_exits_nonzero(self):
        runner = CliRunner(mix_stderr=False)
        with patch("cli.query._fetch", return_value=_ERROR_RESPONSE):
            result = runner.invoke(cli, ["get-metrics", "INVALID"])
        assert result.exit_code != 0


# ── get-risk ──────────────────────────────────────────────────────────────────


class TestGetRisk:
    def test_renders_strategy_id(self):
        result = _run(["get-risk", "EQLS_US_MOM_001"], fetch_return=_RISK_RESPONSE)
        assert result.exit_code == 0
        assert "EQLS_US_MOM_001" in result.output

    def test_renders_total_risk(self):
        result = _run(["get-risk", "EQLS_US_MOM_001"], fetch_return=_RISK_RESPONSE)
        assert "14.85" in result.output

    def test_renders_factor_names(self):
        result = _run(["get-risk", "EQLS_US_MOM_001"], fetch_return=_RISK_RESPONSE)
        assert "market_beta" in result.output
        assert "sector_rotation" in result.output

    def test_period_30d_maps_to_snapshot_date(self):
        runner = CliRunner(mix_stderr=False)
        captured = {}
        def fake_fetch(module, tool, arguments):
            captured["arguments"] = arguments
            return _RISK_RESPONSE
        with patch("cli.query._fetch", side_effect=fake_fetch):
            runner.invoke(cli, ["get-risk", "EQLS_US_MOM_001", "--period", "30d"],
                          catch_exceptions=False)
        assert "snapshot_date" in captured["arguments"]
        assert captured["arguments"]["snapshot_date"] == "2026-03-02"

    def test_period_90d_maps_to_snapshot_date(self):
        runner = CliRunner(mix_stderr=False)
        captured = {}
        def fake_fetch(module, tool, arguments):
            captured["arguments"] = arguments
            return _RISK_RESPONSE
        with patch("cli.query._fetch", side_effect=fake_fetch):
            runner.invoke(cli, ["get-risk", "EQLS_US_MOM_001", "--period", "90d"],
                          catch_exceptions=False)
        assert captured["arguments"]["snapshot_date"] == "2026-01-01"

    def test_period_1y_maps_to_snapshot_date(self):
        runner = CliRunner(mix_stderr=False)
        captured = {}
        def fake_fetch(module, tool, arguments):
            captured["arguments"] = arguments
            return _RISK_RESPONSE
        with patch("cli.query._fetch", side_effect=fake_fetch):
            runner.invoke(cli, ["get-risk", "EQLS_US_MOM_001", "--period", "1y"],
                          catch_exceptions=False)
        assert captured["arguments"]["snapshot_date"] == "2025-04-06"

    def test_no_period_omits_snapshot_date(self):
        runner = CliRunner(mix_stderr=False)
        captured = {}
        def fake_fetch(module, tool, arguments):
            captured["arguments"] = arguments
            return _RISK_RESPONSE
        with patch("cli.query._fetch", side_effect=fake_fetch):
            runner.invoke(cli, ["get-risk", "EQLS_US_MOM_001"], catch_exceptions=False)
        assert "snapshot_date" not in captured["arguments"]

    def test_invalid_period_rejected_by_click(self):
        runner = CliRunner(mix_stderr=False)
        result = runner.invoke(cli, ["get-risk", "EQLS_US_MOM_001", "--period", "1w"])
        assert result.exit_code != 0

    def test_json_flag(self):
        runner = CliRunner(mix_stderr=False)
        with patch("cli.query._fetch", return_value=_RISK_RESPONSE):
            result = runner.invoke(cli, ["--json", "get-risk", "EQLS_US_MOM_001"],
                                   catch_exceptions=False)
        assert result.exit_code == 0
        parsed = json.loads(result.output)
        assert parsed["total_risk"] == 14.85

    def test_server_error_exits_nonzero(self):
        runner = CliRunner(mix_stderr=False)
        with patch("cli.query._fetch", return_value=_ERROR_RESPONSE):
            result = runner.invoke(cli, ["get-risk", "INVALID"])
        assert result.exit_code != 0

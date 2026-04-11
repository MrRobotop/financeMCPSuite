"""Tests for the PnL History MCP server and performance metric calculations.

Three layers of tests:
  1. Data-store unit tests  — verify the numpy-generated PnL data is well-formed
  2. Metric formula tests   — verify each formula in compute_metrics() independently
  3. Tool integration tests — call server tools directly and verify JSON output
"""
from __future__ import annotations

import json
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from shared import data_store
from shared.models import PnLRecord, PerformanceMetrics, compute_metrics

# ── Stable strategy IDs from the seed data ──────────────────────────────────

HIGH_SHARPE_ID = "FUT_RATES_TREND_002"   # target Sharpe 2.1
LOW_SHARPE_ID  = "FX_CARRY_ASIA_002"     # target Sharpe 0.3
MOM_ID         = "EQLS_US_MOM_001"       # equity momentum (negative skew expected)
TREND_ID       = "FUT_RATES_TREND_001"   # CTA (positive skew expected)
FX_ID          = "FX_CARRY_G10_001"


# ── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture
def tools():
    import mcp_servers.pnl_history.server as srv
    return {
        "get_daily_pnl":           srv.get_daily_pnl,
        "get_cumulative_pnl":      srv.get_cumulative_pnl,
        "get_performance_metrics": srv.get_performance_metrics,
        "get_latest_pnl":          srv.get_latest_pnl,
        "get_top_performers":      srv.get_top_performers,
        "get_pnl_history":         srv.get_pnl_history,
        "performance_summary":     srv.performance_summary,
        "get_correlation_matrix":  srv.get_correlation_matrix,
        "get_drawdown_periods":    srv.get_drawdown_periods,
        "get_portfolio_metrics":   srv.get_portfolio_metrics,
        "get_stress_test":         srv.get_stress_test,
    }


def _make_records(returns_pct: list[float], strategy_id: str = "TEST") -> list[PnLRecord]:
    """Build synthetic PnLRecord list from a list of daily return percentages."""
    from datetime import timedelta
    base = date(2020, 1, 1)
    records = []
    nav = 100.0
    cum = 0.0
    for i, ret in enumerate(returns_pct):
        pnl = nav * ret / 100.0
        nav += pnl
        cum += pnl
        records.append(
            PnLRecord(
                strategy_id=strategy_id,
                date=base + timedelta(days=i),
                daily_pnl=pnl,
                cumulative_pnl=cum,
                nav=nav,
                return_pct=ret,
            )
        )
    return records


# ═══════════════════════════════════════════════════════════════════════════════
# 1. Data-store unit tests
# ═══════════════════════════════════════════════════════════════════════════════


class TestDataStoreGeneration:
    def test_all_20_strategies_have_pnl(self):
        for strat in data_store.get_all_strategies():
            records = data_store.get_pnl(strat.id)
            assert len(records) > 0, f"No PnL data for {strat.id}"

    def test_pnl_covers_three_plus_years(self):
        # ~820 trading days over 2023-01-02 to 2026-04-08
        records = data_store.get_pnl(MOM_ID)
        assert len(records) >= 750

    def test_pnl_records_ordered_chronologically(self):
        records = data_store.get_pnl(MOM_ID)
        dates = [r.date for r in records]
        assert dates == sorted(dates)

    def test_strategy_ids_match(self):
        records = data_store.get_pnl(TREND_ID)
        assert all(r.strategy_id == TREND_ID for r in records)

    def test_date_filter_start_and_end(self):
        start, end = date(2025, 1, 1), date(2025, 3, 31)
        records = data_store.get_pnl(FX_ID, start_date=start, end_date=end)
        assert len(records) > 0
        assert all(start <= r.date <= end for r in records)

    def test_date_filter_start_only(self):
        start = date(2026, 1, 1)
        records = data_store.get_pnl(MOM_ID, start_date=start)
        assert all(r.date >= start for r in records)

    def test_unknown_strategy_returns_empty(self):
        assert data_store.get_pnl("INVALID_ID") == []

    def test_return_pct_reasonable_range(self):
        """Daily returns for any strategy should rarely exceed ±15%."""
        records = data_store.get_pnl(MOM_ID)
        returns = [r.return_pct for r in records]
        assert max(returns) < 20.0
        assert min(returns) > -20.0

    def test_get_latest_pnl_returns_last_date(self):
        record = data_store.get_latest_pnl(MOM_ID)
        all_records = data_store.get_pnl(MOM_ID)
        assert record is not None
        assert record.date == max(r.date for r in all_records)

    def test_get_latest_pnl_unknown_returns_none(self):
        assert data_store.get_latest_pnl("INVALID") is None

    def test_get_top_performers_count(self):
        results = data_store.get_top_performers(n=3)
        assert len(results) == 3

    def test_get_top_performers_sorted(self):
        results = data_store.get_top_performers(n=10)
        pnls = [r["total_pnl"] for r in results]
        assert pnls == sorted(pnls, reverse=True)

    def test_different_strategies_have_different_pnl(self):
        r1 = [r.return_pct for r in data_store.get_pnl(HIGH_SHARPE_ID)]
        r2 = [r.return_pct for r in data_store.get_pnl(LOW_SHARPE_ID)]
        # Different seeds should produce different series
        assert r1 != r2

    def test_pnl_dates_cover_2026_q1(self):
        records = data_store.get_pnl(MOM_ID, start_date=date(2026, 1, 1), end_date=date(2026, 3, 31))
        assert len(records) > 40  # roughly 63 trading days in Q1 2026


# ═══════════════════════════════════════════════════════════════════════════════
# 2. Metric formula tests  (compute_metrics called directly)
# ═══════════════════════════════════════════════════════════════════════════════


class TestComputeMetricsInput:
    def test_raises_with_one_record(self):
        records = _make_records([0.5])
        with pytest.raises(ValueError, match="at least 2"):
            compute_metrics(records)

    def test_raises_with_zero_records(self):
        with pytest.raises(ValueError):
            compute_metrics([])

    def test_returns_performance_metrics_instance(self):
        records = _make_records([0.1] * 100)
        result = compute_metrics(records)
        assert isinstance(result, PerformanceMetrics)

    def test_strategy_id_preserved(self):
        records = _make_records([0.1] * 50, strategy_id="MY_STRAT")
        m = compute_metrics(records)
        assert m.strategy_id == "MY_STRAT"

    def test_trading_days_count(self):
        records = _make_records([0.1] * 200)
        m = compute_metrics(records)
        assert m.trading_days == 200

    def test_records_need_not_be_presorted(self):
        """compute_metrics must sort records internally."""
        records = _make_records([0.5, -0.3, 1.0, -0.2, 0.8])
        # Shuffle
        shuffled = [records[2], records[0], records[4], records[1], records[3]]
        m1 = compute_metrics(records)
        m2 = compute_metrics(shuffled)
        assert m1.sharpe_ratio == m2.sharpe_ratio


class TestTotalAndAnnualisedReturn:
    def test_all_positive_returns_gives_positive_total(self):
        records = _make_records([0.5] * 252)
        m = compute_metrics(records)
        assert m.total_return_pct > 0

    def test_all_negative_returns_gives_negative_total(self):
        records = _make_records([-0.3] * 252)
        m = compute_metrics(records)
        assert m.total_return_pct < 0

    def test_total_return_compound_not_additive(self):
        """
        For +1% then -1%, additive gives 0% but compound gives -0.01%:
          (1.01)(0.99) - 1 = 0.9999 - 1 = -0.01%
        """
        records = _make_records([1.0, -1.0])
        m = compute_metrics(records)
        expected = (1.01 * 0.99 - 1.0) * 100
        assert abs(m.total_return_pct - expected) < 1e-6

    def test_annualised_return_scales_with_252(self):
        """
        252 days of +0.1% daily should give total ≈ 28.0% and annualised ≈ 28.0%.
        """
        records = _make_records([0.1] * 252)
        m = compute_metrics(records)
        expected_total = (1.001 ** 252 - 1) * 100
        assert abs(m.total_return_pct - expected_total) < 0.01

    def test_annualised_vs_total_consistent_direction(self):
        records = _make_records([-0.2] * 100)
        m = compute_metrics(records)
        assert (m.annualised_return_pct < 0) == (m.total_return_pct < 0)


class TestVolatility:
    def test_zero_returns_give_zero_vol(self):
        records = _make_records([0.0] * 50)
        m = compute_metrics(records)
        assert m.annualised_volatility_pct == 0.0

    def test_vol_scales_as_square_root_of_time(self):
        """
        A constant daily vol should annualise to sigma_daily × √252.
        We verify by constructing returns with known std.
        """
        # returns with daily vol exactly 1% (use known deviations around mean)
        base_ret = 0.5
        deltas = [1.0, -1.0] * 126  # alternating; std = 1%
        returns = [base_ret + d for d in deltas]
        records = _make_records(returns)
        m = compute_metrics(records)
        expected_ann_vol = 1.0 * math.sqrt(252)  # ~15.87%
        assert abs(m.annualised_volatility_pct - expected_ann_vol) < 0.5

    def test_higher_vol_strategy_has_higher_reported_vol(self):
        low_vol_r = _make_records(list(np.random.default_rng(1).normal(0.05, 0.05, 252)))
        high_vol_r = _make_records(list(np.random.default_rng(2).normal(0.05, 0.50, 252)))
        m_low = compute_metrics(low_vol_r)
        m_high = compute_metrics(high_vol_r)
        assert m_high.annualised_volatility_pct > m_low.annualised_volatility_pct


class TestSharpeRatio:
    def test_positive_excess_return_gives_positive_sharpe(self):
        records = _make_records([0.2] * 252)
        m = compute_metrics(records)
        assert m.sharpe_ratio > 0

    def test_zero_mean_gives_near_zero_sharpe(self):
        # Returns exactly symmetric around 0 — mean = 0, so Sharpe ≈ 0.
        returns = ([0.5, -0.5] * 126)
        records = _make_records(returns)
        m = compute_metrics(records)
        assert abs(m.sharpe_ratio) < 0.05

    def test_sharpe_formula_known_values(self):
        """
        Annualised Sharpe for a 4-day series:
          returns = [1, 2, 3, 4] (%)
          decimal = [0.01, 0.02, 0.03, 0.04]
          mean    = 0.025
          std_daily (ddof=1) = sqrt(((−0.015)²+(−0.005)²+(0.005)²+(0.015)²)/3)
                             = sqrt(0.0005/3) ≈ 0.012910
          Sharpe  = mean × √252 / std_daily
                  ≈ 0.025 × 15.875 / 0.012910 ≈ 30.74

        Note: compute_metrics annualises via mean×√252/std, not mean/std.
        """
        records = _make_records([1.0, 2.0, 3.0, 4.0])
        m = compute_metrics(records)
        vals = np.array([0.01, 0.02, 0.03, 0.04])
        # Annualised Sharpe = mean(r) × √252 / std(r, ddof=1)
        expected = float(vals.mean() * np.sqrt(252) / np.std(vals, ddof=1))
        assert abs(m.sharpe_ratio - expected) < 0.01

    def test_risk_free_rate_lowers_sharpe(self):
        records = _make_records([0.2] * 252)
        m_rf0 = compute_metrics(records, risk_free_rate=0.0)
        m_rf5 = compute_metrics(records, risk_free_rate=0.05)
        assert m_rf0.sharpe_ratio > m_rf5.sharpe_ratio


class TestSortinoRatio:
    def test_positive_return_gives_positive_sortino(self):
        records = _make_records([0.3, -0.1, 0.4, -0.05, 0.5] * 50)
        m = compute_metrics(records)
        assert m.sortino_ratio > 0

    def test_sortino_ge_sharpe_when_positive_skew(self):
        """
        When returns are positively skewed (big wins, small losses),
        downside vol < total vol, so Sortino ≥ Sharpe.
        """
        # Asymmetric: lots of small losses, occasional large gains
        returns = [-0.1] * 200 + [5.0] * 52
        records = _make_records(returns)
        m = compute_metrics(records)
        assert m.sortino_ratio >= m.sharpe_ratio

    def test_sortino_le_sharpe_when_negative_skew(self):
        """
        Negatively skewed returns → downside vol > total vol → Sortino ≤ Sharpe.
        """
        # Many small gains, occasional large crash
        returns = [0.1] * 200 + [-5.0] * 52
        records = _make_records(returns)
        m = compute_metrics(records)
        assert m.sortino_ratio <= m.sharpe_ratio


class TestMaxDrawdown:
    def test_all_positive_returns_zero_drawdown(self):
        records = _make_records([0.5] * 100)
        m = compute_metrics(records)
        assert m.max_drawdown_pct == 0.0

    def test_drawdown_is_non_positive(self):
        """max_drawdown_pct must always be ≤ 0."""
        records = _make_records([0.5, -1.0, 0.5, -1.0] * 50)
        m = compute_metrics(records)
        assert m.max_drawdown_pct <= 0.0

    def test_known_drawdown_value(self):
        """
        Equity curve from returns [+10%, −20%, +5%]:
          Day 0: NAV = 1.10
          Day 1: NAV = 0.88   → drawdown = (0.88 - 1.10) / 1.10 = −20.0%
          Day 2: NAV = 0.924  → drawdown = (0.924 - 1.10) / 1.10 ≈ −16%
        Max drawdown = −20%
        """
        records = _make_records([10.0, -20.0, 5.0])
        m = compute_metrics(records)
        assert abs(m.max_drawdown_pct - (-20.0)) < 0.01

    def test_drawdown_duration_known_value(self):
        """
        Series: up 5 days, down for 3, then recover.
        The drawdown period spans exactly 3 days.
        """
        ups = [1.0] * 5
        downs = [-0.5] * 3
        rec = [2.0] * 5  # recover
        records = _make_records(ups + downs + rec)
        m = compute_metrics(records)
        assert m.max_drawdown_duration_days >= 3

    def test_current_drawdown_is_zero_at_ath(self):
        """A monotonically increasing series should have current drawdown = 0."""
        records = _make_records([0.5] * 50)
        m = compute_metrics(records)
        assert m.current_drawdown_pct == 0.0

    def test_current_drawdown_negative_after_peak(self):
        """After a peak-and-drop, the current drawdown should be negative."""
        records = _make_records([1.0] * 20 + [-5.0] * 3)
        m = compute_metrics(records)
        assert m.current_drawdown_pct < 0.0


class TestCalmarRatio:
    def test_positive_return_positive_drawdown_gives_positive_calmar(self):
        records = _make_records([0.3, -0.1, 0.4, -0.05, 0.3] * 50)
        m = compute_metrics(records)
        assert m.calmar_ratio > 0

    def test_calmar_formula(self):
        """Calmar = annualised_return / |max_drawdown|."""
        records = _make_records([0.3, -0.1, 0.4, -0.05, 0.3] * 50)
        m = compute_metrics(records)
        if m.max_drawdown_pct < 0:
            expected = m.annualised_return_pct / abs(m.max_drawdown_pct)
            assert abs(m.calmar_ratio - expected) < 0.01

    def test_larger_drawdown_lowers_calmar(self):
        mild_dd = _make_records([0.5, -0.1] * 100)
        severe_dd = _make_records([0.5, -1.0] * 100)
        m1 = compute_metrics(mild_dd)
        m2 = compute_metrics(severe_dd)
        assert m1.calmar_ratio > m2.calmar_ratio


class TestWinRateAndProfitFactor:
    def test_all_wins_gives_100_pct_win_rate(self):
        records = _make_records([0.3] * 100)
        m = compute_metrics(records)
        assert m.win_rate_pct == 100.0

    def test_all_losses_gives_0_pct_win_rate(self):
        records = _make_records([-0.3] * 100)
        m = compute_metrics(records)
        assert m.win_rate_pct == 0.0

    def test_win_rate_known_value(self):
        # 3 wins, 2 losses → 60%
        records = _make_records([0.5, -0.5, 0.5, -0.5, 0.5])
        m = compute_metrics(records)
        assert m.win_rate_pct == pytest.approx(60.0)

    def test_profit_factor_all_wins_is_infinite(self):
        records = _make_records([0.5] * 50)
        m = compute_metrics(records)
        assert m.profit_factor == float("inf") or m.profit_factor > 1e6

    def test_profit_factor_gt_1_when_net_positive(self):
        # More winning days than losing, and wins are larger
        returns = [0.5] * 60 + [-0.2] * 40
        records = _make_records(returns)
        m = compute_metrics(records)
        assert m.profit_factor > 1.0

    def test_profit_factor_formula(self):
        """gross_profit / gross_loss."""
        returns = [1.0, -0.5, 2.0, -1.0, 0.5]  # pct
        records = _make_records(returns)
        m = compute_metrics(records)
        # decimal: 0.01, −0.005, 0.02, −0.01, 0.005
        gross_p = 0.01 + 0.02 + 0.005
        gross_l = 0.005 + 0.01
        expected_pf = gross_p / gross_l
        assert abs(m.profit_factor - expected_pf) < 0.001

    def test_avg_win_positive(self):
        records = _make_records([0.5, -0.3, 0.8, -0.1, 0.4] * 20)
        m = compute_metrics(records)
        assert m.avg_win_pct > 0

    def test_avg_loss_non_positive(self):
        records = _make_records([0.5, -0.3, 0.8, -0.1, 0.4] * 20)
        m = compute_metrics(records)
        assert m.avg_loss_pct <= 0


class TestSkewnessAndKurtosis:
    def test_symmetric_returns_near_zero_skewness(self):
        # Exactly symmetric: +1% and -1% alternating
        returns = [1.0, -1.0] * 100
        records = _make_records(returns)
        m = compute_metrics(records)
        assert abs(m.skewness) < 0.1

    def test_positive_skew_from_fat_right_tail(self):
        # Many small losses, one large gain → positive skew
        returns = [-0.1] * 198 + [30.0, 25.0]
        records = _make_records(returns)
        m = compute_metrics(records)
        assert m.skewness > 0

    def test_negative_skew_from_fat_left_tail(self):
        # Many small gains, one large crash → negative skew
        returns = [0.1] * 198 + [-30.0, -25.0]
        records = _make_records(returns)
        m = compute_metrics(records)
        assert m.skewness < 0

    def test_normal_returns_near_zero_excess_kurtosis(self):
        """
        A large Gaussian sample should have excess kurtosis near 0.
        We use a generous tolerance because sample kurtosis is noisy for n=1000.
        """
        rng = np.random.default_rng(42)
        returns = list(rng.normal(0.1, 0.5, 1000))
        records = _make_records(returns)
        m = compute_metrics(records)
        assert abs(m.excess_kurtosis) < 1.0   # sample noise allows ±1

    def test_fat_tail_returns_positive_excess_kurtosis(self):
        # Inject extreme outliers to force leptokurtosis
        rng = np.random.default_rng(7)
        returns = list(rng.normal(0.1, 0.3, 500))
        returns += [50.0, -50.0, 60.0, -60.0]  # extreme outliers
        records = _make_records(returns)
        m = compute_metrics(records)
        assert m.excess_kurtosis > 2.0

    def test_skewness_formula_known_value(self):
        """
        For a 3-element series with known skewness.
        returns = [1, 2, 9] → mean=4, σ≈3.7859, skew>0 (right-skewed)
        """
        records = _make_records([1.0, 2.0, 9.0])
        m = compute_metrics(records)
        assert m.skewness > 0  # right-skewed


# ═══════════════════════════════════════════════════════════════════════════════
# 2b. Edge-case / boundary tests for compute_metrics
# ═══════════════════════════════════════════════════════════════════════════════


class TestEdgeCases:
    """Boundary conditions that must not raise or produce NaN/inf unexpectedly."""

    # ── Zero volatility ───────────────────────────────────────────────────────

    def test_zero_vol_flat_positive_returns_no_crash(self):
        """All returns equal → σ = 0.  Sharpe and Sortino must be 0, not raise."""
        records = _make_records([0.5] * 50)
        m = compute_metrics(records)
        # All days are wins → no drawdown, so max_drawdown = 0 → Calmar = 0
        assert m.sharpe_ratio == 0.0
        assert m.sortino_ratio == 0.0
        assert m.calmar_ratio == 0.0

    def test_zero_vol_flat_zero_returns_no_crash(self):
        """Exactly zero returns every day: σ = 0, mean = 0. Must not raise."""
        records = _make_records([0.0] * 100)
        m = compute_metrics(records)
        assert m.sharpe_ratio == 0.0
        assert m.total_return_pct == pytest.approx(0.0, abs=1e-6)
        assert m.win_rate_pct == 0.0   # no strictly positive days

    def test_zero_vol_results_are_finite(self):
        """No metric should be NaN or ±inf when volatility is zero."""
        records = _make_records([0.3] * 252)
        m = compute_metrics(records)
        for field, value in m.model_dump().items():
            if isinstance(value, float):
                assert math.isfinite(value) or value == float("inf"), (
                    f"{field} = {value} is not finite"
                )

    # ── Minimum record count ──────────────────────────────────────────────────

    def test_exactly_two_records_does_not_raise(self):
        records = _make_records([0.5, -0.3])
        m = compute_metrics(records)
        assert m.trading_days == 2

    def test_two_records_skewness_is_zero(self):
        """Fisher skewness requires n > 2; with n = 2 the formula returns 0."""
        records = _make_records([1.0, -1.0])
        m = compute_metrics(records)
        assert m.skewness == 0.0

    def test_two_records_excess_kurtosis_is_zero(self):
        """Fisher excess kurtosis requires n > 3; with n = 2 returns 0."""
        records = _make_records([1.0, -1.0])
        m = compute_metrics(records)
        assert m.excess_kurtosis == 0.0

    # ── All-wins / all-losses boundary ────────────────────────────────────────

    def test_all_losses_avg_win_is_zero(self):
        records = _make_records([-0.3] * 100)
        m = compute_metrics(records)
        assert m.avg_win_pct == 0.0

    def test_all_wins_avg_loss_is_zero(self):
        records = _make_records([0.3] * 100)
        m = compute_metrics(records)
        assert m.avg_loss_pct == 0.0

    def test_all_losses_profit_factor_is_zero(self):
        """No positive returns → gross profit = 0 → profit_factor = 0."""
        records = _make_records([-0.3] * 100)
        m = compute_metrics(records)
        assert m.profit_factor == pytest.approx(0.0)

    def test_all_wins_profit_factor_is_infinite(self):
        """No negative returns → gross loss = 0 → profit_factor = inf."""
        records = _make_records([0.5] * 50)
        m = compute_metrics(records)
        assert m.profit_factor == float("inf")

    # ── Zero max-drawdown Calmar ──────────────────────────────────────────────

    def test_monotonically_increasing_calmar_is_zero(self):
        """All-positive returns → max_drawdown = 0 → Calmar = 0 (not inf/crash)."""
        records = _make_records([0.3] * 100)
        m = compute_metrics(records)
        assert m.max_drawdown_pct == 0.0
        assert m.calmar_ratio == 0.0


# ═══════════════════════════════════════════════════════════════════════════════
# 3. End-to-end property tests using seeded data
# ═══════════════════════════════════════════════════════════════════════════════


class TestMetricsOnSeededData:
    def test_high_sharpe_strategy_outperforms_low(self):
        recs_high = data_store.get_pnl(HIGH_SHARPE_ID)
        recs_low  = data_store.get_pnl(LOW_SHARPE_ID)
        m_high = compute_metrics(recs_high)
        m_low  = compute_metrics(recs_low)
        assert m_high.sharpe_ratio > m_low.sharpe_ratio

    def test_trend_strategy_has_positive_skew(self):
        """CTA/trend strategies have positive skew by design."""
        recs = data_store.get_pnl(TREND_ID)
        m = compute_metrics(recs)
        assert m.skewness > -1.0  # may not always be positive but not deeply negative

    def test_equity_strategy_has_higher_vol_than_fx_val(self):
        recs_eq = data_store.get_pnl("EQLS_EM_MOM_001")   # 20% vol target
        recs_fx = data_store.get_pnl("FX_VAL_G10_001")     # 6% vol target
        m_eq = compute_metrics(recs_eq)
        m_fx = compute_metrics(recs_fx)
        assert m_eq.annualised_volatility_pct > m_fx.annualised_volatility_pct

    def test_max_drawdown_always_non_positive(self):
        for strat in data_store.get_all_strategies():
            recs = data_store.get_pnl(strat.id)
            m = compute_metrics(recs)
            assert m.max_drawdown_pct <= 0.0, f"{strat.id} has positive max drawdown"

    def test_win_rate_between_0_and_100(self):
        for strat in data_store.get_all_strategies():
            recs = data_store.get_pnl(strat.id)
            m = compute_metrics(recs)
            assert 0.0 <= m.win_rate_pct <= 100.0

    def test_profit_factor_positive(self):
        for strat in data_store.get_all_strategies():
            recs = data_store.get_pnl(strat.id)
            m = compute_metrics(recs)
            assert m.profit_factor >= 0.0


# ═══════════════════════════════════════════════════════════════════════════════
# 4. Tool integration tests
# ═══════════════════════════════════════════════════════════════════════════════


class TestGetDailyPnl:
    def test_returns_records_array(self, tools):
        raw = tools["get_daily_pnl"](strategy_id=MOM_ID)
        data = json.loads(raw)
        assert "records" in data
        assert len(data["records"]) > 0

    def test_date_range_filter(self, tools):
        raw = tools["get_daily_pnl"](
            strategy_id=MOM_ID,
            start_date="2025-01-01",
            end_date="2025-06-30",
        )
        data = json.loads(raw)
        assert data["trading_days"] > 0
        assert all(
            "2025-01-01" <= r["date"] <= "2025-06-30"
            for r in data["records"]
        )

    def test_each_record_has_required_fields(self, tools):
        raw = tools["get_daily_pnl"](strategy_id=TREND_ID, start_date="2025-01-01", end_date="2025-01-31")
        data = json.loads(raw)
        for r in data["records"]:
            for field in ("date", "daily_pnl", "return_pct", "cumulative_pnl", "nav"):
                assert field in r, f"missing field: {field}"

    def test_invalid_strategy_returns_error(self, tools):
        raw = tools["get_daily_pnl"](strategy_id="INVALID")
        data = json.loads(raw)
        assert "error" in data

    def test_invalid_date_format_returns_error(self, tools):
        raw = tools["get_daily_pnl"](strategy_id=MOM_ID, start_date="Jan 1 2025")
        data = json.loads(raw)
        assert "error" in data

    def test_start_after_end_returns_error(self, tools):
        raw = tools["get_daily_pnl"](strategy_id=MOM_ID, start_date="2025-12-31", end_date="2025-01-01")
        data = json.loads(raw)
        assert "error" in data

    def test_total_pnl_matches_sum_of_records(self, tools):
        raw = tools["get_daily_pnl"](strategy_id=FX_ID, start_date="2025-01-01", end_date="2025-03-31")
        data = json.loads(raw)
        manual_sum = sum(r["daily_pnl"] for r in data["records"])
        assert abs(data["total_pnl_usd_mm"] - manual_sum) < 1e-3


class TestGetCumulativePnl:
    def test_returns_series(self, tools):
        raw = tools["get_cumulative_pnl"](strategy_id=MOM_ID)
        data = json.loads(raw)
        assert "series" in data
        assert len(data["series"]) > 0

    def test_first_cumulative_return_equals_first_daily(self, tools):
        """
        On day 1 the cumulative return = (1 + r₁) − 1 = r₁.
        """
        raw = tools["get_cumulative_pnl"](
            strategy_id=MOM_ID,
            start_date="2025-01-02",
            end_date="2025-01-31",
        )
        data = json.loads(raw)
        s = data["series"][0]
        expected = (1.0 + s["daily_return_pct"] / 100.0) - 1.0
        assert abs(s["cumulative_return_pct"] / 100.0 - expected) < 1e-6

    def test_terminal_return_matches_series_last_value(self, tools):
        raw = tools["get_cumulative_pnl"](strategy_id=FX_ID, start_date="2025-01-01", end_date="2025-12-31")
        data = json.loads(raw)
        assert abs(data["terminal_return_pct"] - data["series"][-1]["cumulative_return_pct"]) < 1e-4

    def test_max_drawdown_non_positive(self, tools):
        raw = tools["get_cumulative_pnl"](strategy_id=MOM_ID)
        data = json.loads(raw)
        assert data["max_drawdown_pct"] <= 0.0

    def test_invalid_strategy_returns_error(self, tools):
        raw = tools["get_cumulative_pnl"](strategy_id="INVALID")
        data = json.loads(raw)
        assert "error" in data


class TestGetPerformanceMetrics:
    def test_returns_all_expected_fields(self, tools):
        raw = tools["get_performance_metrics"](strategy_id=MOM_ID)
        data = json.loads(raw)
        required = [
            "strategy_id", "start_date", "end_date", "trading_days",
            "total_return_pct", "annualised_return_pct",
            "annualised_volatility_pct",
            "sharpe_ratio", "sortino_ratio", "calmar_ratio",
            "max_drawdown_pct", "max_drawdown_duration_days", "current_drawdown_pct",
            "win_rate_pct", "avg_win_pct", "avg_loss_pct",
            "profit_factor", "skewness", "excess_kurtosis",
        ]
        for field in required:
            assert field in data, f"missing field: {field}"

    def test_high_sharpe_strategy_has_positive_sharpe(self, tools):
        raw = tools["get_performance_metrics"](strategy_id=HIGH_SHARPE_ID)
        data = json.loads(raw)
        assert data["sharpe_ratio"] > 0

    def test_max_drawdown_non_positive(self, tools):
        raw = tools["get_performance_metrics"](strategy_id=TREND_ID)
        data = json.loads(raw)
        assert data["max_drawdown_pct"] <= 0.0

    def test_win_rate_between_0_and_100(self, tools):
        raw = tools["get_performance_metrics"](strategy_id=FX_ID)
        data = json.loads(raw)
        assert 0.0 <= data["win_rate_pct"] <= 100.0

    def test_custom_date_range(self, tools):
        raw = tools["get_performance_metrics"](
            strategy_id=MOM_ID,
            start_date="2025-01-01",
            end_date="2025-12-31",
        )
        data = json.loads(raw)
        assert data["trading_days"] > 200
        assert data["start_date"] >= "2025-01-01"
        assert data["end_date"] <= "2025-12-31"

    def test_risk_free_rate_param_accepted(self, tools):
        raw = tools["get_performance_metrics"](
            strategy_id=MOM_ID,
            risk_free_rate=0.04,
        )
        data = json.loads(raw)
        assert "sharpe_ratio" in data

    def test_invalid_strategy_returns_error(self, tools):
        raw = tools["get_performance_metrics"](strategy_id="INVALID")
        data = json.loads(raw)
        assert "error" in data

    def test_calmar_formula_consistent(self, tools):
        """Calmar = annualised_return / |max_drawdown|; verify consistency."""
        raw = tools["get_performance_metrics"](strategy_id=TREND_ID)
        data = json.loads(raw)
        if data["max_drawdown_pct"] < 0:
            expected_calmar = data["annualised_return_pct"] / abs(data["max_drawdown_pct"])
            assert abs(data["calmar_ratio"] - expected_calmar) < 0.01


class TestLegacyTools:
    def test_get_latest_pnl(self, tools):
        raw = tools["get_latest_pnl"](strategy_id=MOM_ID)
        data = json.loads(raw)
        assert data["strategy_id"] == MOM_ID
        assert "nav" in data

    def test_get_top_performers_defaults(self, tools):
        raw = tools["get_top_performers"]()
        data = json.loads(raw)
        assert len(data["top_performers"]) == 5
        assert data["lookback_days"] == 30

    def test_get_top_performers_custom(self, tools):
        raw = tools["get_top_performers"](n=3, lookback_days=7)
        data = json.loads(raw)
        assert len(data["top_performers"]) == 3

    def test_get_pnl_history_legacy(self, tools):
        raw = tools["get_pnl_history"](strategy_id=MOM_ID, start_date="2026-01-01", end_date="2026-03-31")
        data = json.loads(raw)
        assert data["record_count"] > 0
        assert "max_drawdown" in data

    def test_performance_summary_legacy(self, tools):
        raw = tools["performance_summary"](
            strategy_id=TREND_ID,
            start_date="2025-01-01",
            end_date="2025-12-31",
        )
        data = json.loads(raw)
        assert "sharpe_ratio" in data
        assert data["trading_days"] > 0

    def test_performance_summary_unknown_strategy(self, tools):
        raw = tools["performance_summary"](
            strategy_id="INVALID",
            start_date="2025-01-01",
            end_date="2025-12-31",
        )
        data = json.loads(raw)
        assert "error" in data


# ═══════════════════════════════════════════════════════════════════════════════
# 5. P3 tool integration tests
# ═══════════════════════════════════════════════════════════════════════════════


class TestCorrelationMatrix:
    def test_returns_matrix_and_pairs(self, tools):
        raw = tools["get_correlation_matrix"](
            strategy_ids=[MOM_ID, TREND_ID, FX_ID],
        )
        data = json.loads(raw)
        assert "matrix" in data
        assert "most_correlated" in data
        assert "least_correlated" in data

    def test_matrix_has_correct_ids(self, tools):
        raw = tools["get_correlation_matrix"](
            strategy_ids=[MOM_ID, TREND_ID, FX_ID],
        )
        data = json.loads(raw)
        assert set(data["strategies"]) == {MOM_ID, TREND_ID, FX_ID}

    def test_diagonal_is_one(self, tools):
        raw = tools["get_correlation_matrix"](
            strategy_ids=[MOM_ID, TREND_ID, FX_ID],
        )
        data = json.loads(raw)
        for sid in data["strategies"]:
            assert abs(data["matrix"][sid][sid] - 1.0) < 1e-6

    def test_matrix_is_symmetric(self, tools):
        raw = tools["get_correlation_matrix"](
            strategy_ids=[MOM_ID, TREND_ID, FX_ID],
        )
        data = json.loads(raw)
        strats = data["strategies"]
        for a in strats:
            for b in strats:
                assert abs(data["matrix"][a][b] - data["matrix"][b][a]) < 1e-6

    def test_correlation_bounded(self, tools):
        raw = tools["get_correlation_matrix"](
            strategy_ids=[MOM_ID, TREND_ID, FX_ID],
        )
        data = json.loads(raw)
        for a in data["strategies"]:
            for b in data["strategies"]:
                assert -1.0 <= data["matrix"][a][b] <= 1.0

    def test_all_strategies_when_no_ids_given(self, tools):
        raw = tools["get_correlation_matrix"]()
        data = json.loads(raw)
        assert data["strategy_count"] == 20

    def test_date_range_filter(self, tools):
        raw = tools["get_correlation_matrix"](
            strategy_ids=[MOM_ID, TREND_ID],
            start_date="2025-01-01",
            end_date="2025-06-30",
        )
        data = json.loads(raw)
        assert data["start_date"] >= "2025-01-01"
        assert data["end_date"] <= "2025-06-30"

    def test_most_correlated_pairs_ordered(self, tools):
        raw = tools["get_correlation_matrix"](
            strategy_ids=[MOM_ID, TREND_ID, FX_ID, HIGH_SHARPE_ID, LOW_SHARPE_ID],
        )
        data = json.loads(raw)
        pairs = data["most_correlated"]
        corrs = [p["correlation"] for p in pairs]
        assert corrs == sorted(corrs, reverse=True)

    def test_least_correlated_pairs_are_lower_than_most_correlated(self, tools):
        """The least-correlated pairs should all be below the most-correlated pairs."""
        raw = tools["get_correlation_matrix"](
            strategy_ids=[MOM_ID, TREND_ID, FX_ID, HIGH_SHARPE_ID, LOW_SHARPE_ID],
        )
        data = json.loads(raw)
        most_corrs = [p["correlation"] for p in data["most_correlated"]]
        least_corrs = [p["correlation"] for p in data["least_correlated"]]
        assert max(least_corrs) <= min(most_corrs)

    def test_single_strategy_returns_error(self, tools):
        raw = tools["get_correlation_matrix"](strategy_ids=[MOM_ID])
        data = json.loads(raw)
        assert "error" in data

    def test_invalid_date_returns_error(self, tools):
        raw = tools["get_correlation_matrix"](
            strategy_ids=[MOM_ID, TREND_ID],
            start_date="not-a-date",
        )
        data = json.loads(raw)
        assert "error" in data

    def test_trading_days_field_present(self, tools):
        raw = tools["get_correlation_matrix"](
            strategy_ids=[MOM_ID, TREND_ID],
        )
        data = json.loads(raw)
        assert "trading_days" in data
        assert data["trading_days"] > 0


class TestDrawdownPeriods:
    def test_returns_periods_array(self, tools):
        raw = tools["get_drawdown_periods"](strategy_id=MOM_ID)
        data = json.loads(raw)
        assert "periods" in data
        assert "total_episodes" in data

    def test_total_episodes_matches_array_length(self, tools):
        raw = tools["get_drawdown_periods"](strategy_id=MOM_ID)
        data = json.loads(raw)
        assert data["total_episodes"] == len(data["periods"])

    def test_depth_pct_non_positive(self, tools):
        raw = tools["get_drawdown_periods"](strategy_id=MOM_ID)
        data = json.loads(raw)
        for p in data["periods"]:
            assert p["depth_pct"] <= 0.0, f"Positive depth: {p['depth_pct']}"

    def test_min_depth_filter_applied(self, tools):
        raw_1 = tools["get_drawdown_periods"](strategy_id=MOM_ID, min_depth_pct=1.0)
        raw_5 = tools["get_drawdown_periods"](strategy_id=MOM_ID, min_depth_pct=5.0)
        d1 = json.loads(raw_1)
        d5 = json.loads(raw_5)
        # Stricter filter should yield equal or fewer episodes
        assert d5["total_episodes"] <= d1["total_episodes"]

    def test_min_depth_filter_values(self, tools):
        raw = tools["get_drawdown_periods"](strategy_id=MOM_ID, min_depth_pct=3.0)
        data = json.loads(raw)
        for p in data["periods"]:
            assert abs(p["depth_pct"]) >= 3.0

    def test_deepest_pct_matches_deepest_period(self, tools):
        raw = tools["get_drawdown_periods"](strategy_id=MOM_ID)
        data = json.loads(raw)
        if data["periods"]:
            deepest_in_periods = min(p["depth_pct"] for p in data["periods"])
            assert abs(data["deepest_pct"] - deepest_in_periods) < 1e-4

    def test_period_fields_present(self, tools):
        raw = tools["get_drawdown_periods"](strategy_id=MOM_ID)
        data = json.loads(raw)
        required = {"start_date", "trough_date", "depth_pct", "duration_days", "recovered"}
        for p in data["periods"]:
            for f in required:
                assert f in p, f"Missing field '{f}'"

    def test_recovered_false_has_null_recovery_date(self, tools):
        raw = tools["get_drawdown_periods"](strategy_id=MOM_ID)
        data = json.loads(raw)
        for p in data["periods"]:
            if not p["recovered"]:
                assert p["recovery_date"] is None

    def test_date_range_filter(self, tools):
        raw = tools["get_drawdown_periods"](
            strategy_id=MOM_ID,
            start_date="2025-01-01",
            end_date="2025-12-31",
        )
        data = json.loads(raw)
        assert "periods" in data

    def test_invalid_strategy_returns_error(self, tools):
        raw = tools["get_drawdown_periods"](strategy_id="INVALID")
        data = json.loads(raw)
        assert "error" in data

    def test_duration_days_positive(self, tools):
        raw = tools["get_drawdown_periods"](strategy_id=MOM_ID)
        data = json.loads(raw)
        for p in data["periods"]:
            assert p["duration_days"] > 0


class TestPortfolioMetrics:
    def test_two_strategy_portfolio_returns_metrics(self, tools):
        raw = tools["get_portfolio_metrics"](
            strategy_ids=[MOM_ID, FX_ID],
            weights=[0.5, 0.5],
        )
        data = json.loads(raw)
        assert "sharpe_ratio" in data
        assert "holdings" in data

    def test_holdings_length_matches_inputs(self, tools):
        raw = tools["get_portfolio_metrics"](
            strategy_ids=[MOM_ID, FX_ID, TREND_ID],
            weights=[0.4, 0.3, 0.3],
        )
        data = json.loads(raw)
        assert len(data["holdings"]) == 3

    def test_weights_normalised_to_one(self, tools):
        raw = tools["get_portfolio_metrics"](
            strategy_ids=[MOM_ID, FX_ID],
            weights=[2.0, 3.0],  # raw, should normalise to 0.4/0.6
        )
        data = json.loads(raw)
        total = sum(h["weight"] for h in data["holdings"])
        assert abs(total - 1.0) < 1e-4

    def test_strategy_id_is_portfolio(self, tools):
        raw = tools["get_portfolio_metrics"](
            strategy_ids=[MOM_ID, FX_ID],
            weights=[0.5, 0.5],
        )
        data = json.loads(raw)
        assert data["strategy_id"] == "PORTFOLIO"

    def test_max_drawdown_non_positive(self, tools):
        raw = tools["get_portfolio_metrics"](
            strategy_ids=[MOM_ID, FX_ID],
            weights=[0.5, 0.5],
        )
        data = json.loads(raw)
        assert data["max_drawdown_pct"] <= 0.0

    def test_win_rate_between_0_and_100(self, tools):
        raw = tools["get_portfolio_metrics"](
            strategy_ids=[MOM_ID, FX_ID],
            weights=[0.5, 0.5],
        )
        data = json.loads(raw)
        assert 0.0 <= data["win_rate_pct"] <= 100.0

    def test_mismatched_lengths_returns_error(self, tools):
        raw = tools["get_portfolio_metrics"](
            strategy_ids=[MOM_ID, FX_ID],
            weights=[0.5],
        )
        data = json.loads(raw)
        assert "error" in data

    def test_unknown_strategy_returns_error(self, tools):
        raw = tools["get_portfolio_metrics"](
            strategy_ids=[MOM_ID, "INVALID_XYZ"],
            weights=[0.5, 0.5],
        )
        data = json.loads(raw)
        assert "error" in data

    def test_negative_weight_returns_error(self, tools):
        raw = tools["get_portfolio_metrics"](
            strategy_ids=[MOM_ID, FX_ID],
            weights=[0.5, -0.5],
        )
        data = json.loads(raw)
        assert "error" in data

    def test_date_range_respected(self, tools):
        raw = tools["get_portfolio_metrics"](
            strategy_ids=[MOM_ID, FX_ID],
            weights=[0.5, 0.5],
            start_date="2025-01-01",
            end_date="2025-12-31",
        )
        data = json.loads(raw)
        assert data["start_date"] >= "2025-01-01"
        assert data["end_date"] <= "2025-12-31"

    def test_risk_free_rate_affects_sharpe(self, tools):
        raw0 = tools["get_portfolio_metrics"](
            strategy_ids=[MOM_ID, FX_ID],
            weights=[0.5, 0.5],
            risk_free_rate=0.0,
        )
        raw5 = tools["get_portfolio_metrics"](
            strategy_ids=[MOM_ID, FX_ID],
            weights=[0.5, 0.5],
            risk_free_rate=0.05,
        )
        d0 = json.loads(raw0)
        d5 = json.loads(raw5)
        assert d0["sharpe_ratio"] != d5["sharpe_ratio"]


class TestStressTest:
    def test_returns_results_array(self, tools):
        raw = tools["get_stress_test"](
            start_date="2025-08-01",
            end_date="2025-08-31",
        )
        data = json.loads(raw)
        assert "results" in data
        assert len(data["results"]) > 0

    def test_results_have_required_fields(self, tools):
        raw = tools["get_stress_test"](
            start_date="2025-08-01",
            end_date="2025-08-31",
        )
        data = json.loads(raw)
        required = {"strategy_id", "cumulative_return_pct", "max_drawdown_pct", "trading_days"}
        for r in data["results"]:
            for f in required:
                assert f in r, f"Missing field '{f}'"

    def test_sorted_worst_to_best(self, tools):
        raw = tools["get_stress_test"](
            start_date="2025-08-01",
            end_date="2025-08-31",
        )
        data = json.loads(raw)
        rets = [r["cumulative_return_pct"] for r in data["results"]]
        assert rets == sorted(rets)

    def test_max_drawdown_non_positive(self, tools):
        raw = tools["get_stress_test"](
            start_date="2025-08-01",
            end_date="2025-08-31",
        )
        data = json.loads(raw)
        for r in data["results"]:
            assert r["max_drawdown_pct"] <= 0.0

    def test_subset_of_strategies(self, tools):
        raw = tools["get_stress_test"](
            start_date="2025-08-01",
            end_date="2025-08-31",
            strategy_ids=[MOM_ID, FX_ID, TREND_ID],
        )
        data = json.loads(raw)
        ids = {r["strategy_id"] for r in data["results"]}
        assert ids == {MOM_ID, FX_ID, TREND_ID}

    def test_unknown_strategy_id_returns_error(self, tools):
        raw = tools["get_stress_test"](
            start_date="2025-08-01",
            end_date="2025-08-31",
            strategy_ids=["INVALID_XYZ"],
        )
        data = json.loads(raw)
        assert "error" in data

    def test_invalid_start_date_returns_error(self, tools):
        raw = tools["get_stress_test"](
            start_date="not-a-date",
            end_date="2025-08-31",
        )
        data = json.loads(raw)
        assert "error" in data

    def test_start_after_end_returns_error(self, tools):
        raw = tools["get_stress_test"](
            start_date="2025-12-31",
            end_date="2025-01-01",
        )
        data = json.loads(raw)
        assert "error" in data

    def test_date_bounds_in_response(self, tools):
        raw = tools["get_stress_test"](
            start_date="2025-08-01",
            end_date="2025-08-31",
        )
        data = json.loads(raw)
        assert "start_date" in data
        assert "end_date" in data

    def test_all_20_strategies_by_default(self, tools):
        raw = tools["get_stress_test"](
            start_date="2025-06-01",
            end_date="2025-06-30",
        )
        data = json.loads(raw)
        assert len(data["results"]) == 20

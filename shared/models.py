"""Pydantic data models and performance metric calculations for the Finance MCP Suite.

Metric calculations live here (rather than in the server) so they can be
tested independently and reused across all three MCP servers.

All metric formulae are implemented from scratch using NumPy and pandas —
no external finance library is required.
"""
from __future__ import annotations

from datetime import date
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field


# ── Strategy ──────────────────────────────────────────────────────────────────

StrategyType = Literal["equity", "futures", "fx"]
StrategyStatus = Literal["live", "paper", "retired"]
RebalanceFreq = Literal["daily", "weekly", "monthly", "quarterly"]


class Strategy(BaseModel):
    """Core strategy record.  Used by all three MCP servers."""

    id: str = Field(description="Code name, e.g. 'EQLS_US_MOM_001'")
    name: str = Field(description="Human-readable display name")
    strategy_type: StrategyType = Field(description="Top-level asset class: equity | futures | fx")
    creation_date: date = Field(description="Date the strategy was created in the system")
    inception_date: date | None = Field(
        default=None,
        description="Date first deployed with real (or paper-live) capital; None while in development",
    )
    aum_millions: float = Field(ge=0, description="AUM in USD millions (0 for paper/retired)")
    status: StrategyStatus = Field(description="live | paper | retired")
    author: str = Field(description="Quant/PM who owns the strategy")
    universe: str = Field(description="Tradeable universe, e.g. 'S&P 500 constituents'")
    rebalance_frequency: RebalanceFreq = Field(description="Rebalance cadence")
    description: str = Field(description="Plain-text strategy summary")


class StrategySummary(BaseModel):
    """Lightweight view returned by list_strategies."""

    id: str
    name: str
    strategy_type: StrategyType
    creation_date: date
    aum_millions: float
    status: StrategyStatus
    author: str


class StrategyListResult(BaseModel):
    """Envelope returned by list_strategies, including aggregate stats."""

    filters_applied: dict[str, str]
    total_matched: int
    total_aum_millions: float
    count_by_status: dict[str, int]
    count_by_type: dict[str, int]
    strategies: list[StrategySummary]


# ── PnL ───────────────────────────────────────────────────────────────────────


class PnLRecord(BaseModel):
    strategy_id: str
    date: date
    daily_pnl: float
    cumulative_pnl: float
    nav: float = Field(ge=0, description="Net Asset Value in USD millions")
    return_pct: float = Field(description="Daily return as a percentage (e.g. 0.75 means 0.75%)")


class PnLSummary(BaseModel):
    strategy_id: str
    strategy_name: str
    start_date: date
    end_date: date
    total_return_pct: float
    max_drawdown_pct: float
    records: list[PnLRecord]


# ── Performance Metrics ───────────────────────────────────────────────────────


class PerformanceMetrics(BaseModel):
    """Comprehensive risk-adjusted performance metrics for a strategy.

    All percentage fields are expressed as percentages (e.g. 12.5 means 12.5%).
    All ratio fields are dimensionless.
    """

    strategy_id: str
    start_date: date
    end_date: date
    trading_days: int

    # ── Return ────────────────────────────────────────────────────────────────
    total_return_pct: float = Field(
        description="Compound total return over the period (%)"
    )
    annualised_return_pct: float = Field(
        description="CAGR: total_return annualised to 252 trading days (%)"
    )

    # ── Risk ──────────────────────────────────────────────────────────────────
    annualised_volatility_pct: float = Field(
        description="Annualised standard deviation of daily returns (%)"
    )
    sharpe_ratio: float = Field(
        description="(R_annual - R_f) / σ_annual; R_f = annualised risk-free rate"
    )
    sortino_ratio: float = Field(
        description="(R_annual - R_f) / σ_downside; denominator uses only negative returns"
    )
    calmar_ratio: float = Field(
        description="R_annual / |MaxDrawdown|; measures return per unit of worst loss"
    )

    # ── Drawdown ──────────────────────────────────────────────────────────────
    max_drawdown_pct: float = Field(
        description="Largest peak-to-trough decline in equity curve (%); always ≤ 0"
    )
    max_drawdown_duration_days: int = Field(
        description="Longest consecutive run of trading days spent below the prior peak"
    )
    current_drawdown_pct: float = Field(
        description="Distance of the final NAV from its all-time high (%); 0 if at ATH"
    )

    # ── Distribution ──────────────────────────────────────────────────────────
    win_rate_pct: float = Field(
        description="Fraction of trading days with positive return (%)"
    )
    avg_win_pct: float = Field(
        description="Mean return on winning days (%)"
    )
    avg_loss_pct: float = Field(
        description="Mean return on losing days (%; always ≤ 0)"
    )
    profit_factor: float = Field(
        description="Gross profit / gross loss; > 1 implies net positive expectancy"
    )
    skewness: float = Field(
        description="Fisher-adjusted skewness of the daily return distribution"
    )
    excess_kurtosis: float = Field(
        description="Fisher-adjusted excess kurtosis (0 = Normal, > 0 = fat tails)"
    )


# ── Metric calculation ────────────────────────────────────────────────────────


def compute_metrics(
    records: list[PnLRecord],
    risk_free_rate: float = 0.0,
) -> PerformanceMetrics:
    """Compute comprehensive performance metrics from a list of :class:`PnLRecord`.

    All formulae are implemented using NumPy/pandas with no external finance
    library.  ``return_pct`` values are treated as percentages (e.g. ``0.75``
    means a 0.75% daily return).

    Parameters
    ----------
    records:
        Daily PnL records for one strategy.  Internally sorted by date; must
        contain at least 2 records.
    risk_free_rate:
        Annualised risk-free rate expressed as a decimal (default ``0.0``).
        Used in Sharpe and Sortino numerators.

    Returns
    -------
    PerformanceMetrics

    Raises
    ------
    ValueError
        If fewer than 2 records are provided.
    """
    if len(records) < 2:
        raise ValueError(
            f"Need at least 2 records to compute metrics, got {len(records)}."
        )

    df = (
        pd.DataFrame([r.model_dump() for r in records])
        .sort_values("date")
        .reset_index(drop=True)
    )

    # Daily returns as decimal fractions (0.0075 for a 0.75% return)
    r: np.ndarray = (df["return_pct"].to_numpy(dtype=float)) / 100.0
    n = len(r)

    # ── Total and Annualised Return ───────────────────────────────────────────
    #
    # Compound growth factor = ∏ᵢ (1 + rᵢ)
    # Total return  = growth_factor − 1
    # Annualised return (CAGR) = growth_factor^(252/n) − 1
    #
    # Using CAGR rather than arithmetic mean avoids compounding bias over
    # multi-year horizons.
    growth: float = float(np.prod(1.0 + r))
    total_ret: float = growth - 1.0
    annualised_ret: float = float(growth ** (252.0 / n)) - 1.0

    # ── Volatility ────────────────────────────────────────────────────────────
    #
    # σ_daily  = std(r, ddof=1)          — sample std for unbiased estimation
    # σ_annual = σ_daily × √252          — scale by √trading_days_per_year
    #
    # The √252 scaling assumes i.i.d. returns; serial correlation would require
    # a Newey-West or GMM correction, but for daily data the difference is small.
    sigma_daily: float = float(np.std(r, ddof=1))
    sigma_annual: float = sigma_daily * np.sqrt(252.0)

    # ── Sharpe Ratio ─────────────────────────────────────────────────────────
    #
    # Sharpe = (R_annual − R_f) / σ_annual
    #
    # Equivalently computed from daily excess returns and then annualised:
    #   Sharpe = mean(rᵢ − rf_daily) × √252 / std(rᵢ − rf_daily)
    #
    # Both forms are equivalent for constant rf.  We use the daily form for
    # numerical precision.
    rf_daily: float = float((1.0 + risk_free_rate) ** (1.0 / 252.0) - 1.0)
    excess_r: np.ndarray = r - rf_daily
    if sigma_daily > 0:
        sharpe: float = float(np.mean(excess_r) * np.sqrt(252.0) / np.std(excess_r, ddof=1))
    else:
        sharpe = 0.0

    # ── Sortino Ratio ─────────────────────────────────────────────────────────
    #
    # Sortino = (R_annual − R_f) / σ_downside
    #
    # σ_downside = std(min(rᵢ − rf_daily, 0), ddof=1) × √252
    #
    # Only negative excess returns enter the denominator, penalising downside
    # risk without penalising upside volatility (unlike Sharpe).
    downside: np.ndarray = excess_r[excess_r < 0]
    if len(downside) > 1:
        sigma_downside: float = float(np.std(downside, ddof=1)) * np.sqrt(252.0)
    else:
        sigma_downside = sigma_annual  # fallback: no negative days
    sortino: float = float((annualised_ret - risk_free_rate) / sigma_downside) if sigma_downside > 0 else 0.0

    # ── Max Drawdown ──────────────────────────────────────────────────────────
    #
    # Equity curve: E(t) = ∏ᵢ₌₀ᵗ (1 + rᵢ)   (starts at 1.0)
    # Running peak: P(t) = max(E(0), E(1), …, E(t))
    # Drawdown:     D(t) = (E(t) − P(t)) / P(t)   ≤ 0 always
    # MaxDrawdown   = min D(t) over all t           (most negative value)
    equity: pd.Series = pd.Series(np.cumprod(1.0 + r))
    running_peak: pd.Series = equity.cummax()
    dd_series: pd.Series = (equity - running_peak) / running_peak
    max_dd: float = float(dd_series.min())

    # Max drawdown duration: longest continuous run of days spent below the
    # prior peak (i.e. D(t) < 0).  Measured in trading days.
    in_drawdown: np.ndarray = (dd_series.to_numpy() < 0)
    max_dur: int = 0
    cur_dur: int = 0
    for flag in in_drawdown:
        if flag:
            cur_dur += 1
            if cur_dur > max_dur:
                max_dur = cur_dur
        else:
            cur_dur = 0

    # Current drawdown: how far below the all-time-high is the last observation?
    current_dd: float = float(dd_series.iloc[-1])

    # ── Calmar Ratio ──────────────────────────────────────────────────────────
    #
    # Calmar = R_annual / |MaxDrawdown|
    #
    # Measures annualised return earned per unit of worst historical loss.
    # Higher is better; < 0 signals a loss-making strategy.
    calmar: float = float(annualised_ret / abs(max_dd)) if max_dd < 0 else 0.0

    # ── Win Rate ──────────────────────────────────────────────────────────────
    #
    # WinRate = #{rᵢ > 0} / n
    #
    # Days with exactly zero return are excluded from both wins and losses.
    n_wins: int = int(np.sum(r > 0))
    n_losses: int = int(np.sum(r < 0))
    win_rate: float = n_wins / n

    # ── Avg Win / Avg Loss ────────────────────────────────────────────────────
    avg_win: float = float(r[r > 0].mean()) if n_wins > 0 else 0.0
    avg_loss: float = float(r[r < 0].mean()) if n_losses > 0 else 0.0

    # ── Profit Factor ─────────────────────────────────────────────────────────
    #
    # PF = Σ(positive returns) / |Σ(negative returns)|
    #
    # PF > 1 → gross profit exceeds gross loss (positive expectancy).
    # PF = 1 → break-even.  PF → ∞ when there are no losing days.
    gross_profit: float = float(r[r > 0].sum()) if n_wins > 0 else 0.0
    gross_loss: float = float(abs(r[r < 0].sum())) if n_losses > 0 else 0.0
    profit_factor: float = (gross_profit / gross_loss) if gross_loss > 1e-12 else float("inf")

    # ── Skewness (Fisher, bias-corrected) ─────────────────────────────────────
    #
    # Sample skewness with small-sample correction (Joanes & Gill 1998):
    #
    #   S = n/((n−1)(n−2)) × Σ((rᵢ−μ̄)/σ)³
    #
    # Negative S → left tail is heavier (crash risk common in carry strategies).
    # Positive S → right tail is heavier (trend-following strategies).
    mu: float = float(np.mean(r))
    if sigma_daily > 0 and n > 2:
        skewness: float = float(
            (n / ((n - 1) * (n - 2)))
            * float(np.sum(((r - mu) / sigma_daily) ** 3))
        )
    else:
        skewness = 0.0

    # ── Excess Kurtosis (Fisher, bias-corrected) ───────────────────────────────
    #
    # Sample excess kurtosis with small-sample correction:
    #
    #   K_excess = [n(n+1)/((n−1)(n−2)(n−3))] × Σ((rᵢ−μ̄)/σ)⁴
    #              − 3(n−1)²/((n−2)(n−3))
    #
    # K_excess = 0 for a Normal distribution.
    # K_excess > 0 indicates fat tails (leptokurtic); common in daily returns.
    if sigma_daily > 0 and n > 3:
        z4: float = float(np.sum(((r - mu) / sigma_daily) ** 4))
        excess_kurtosis: float = (
            (n * (n + 1)) / ((n - 1) * (n - 2) * (n - 3)) * z4
            - 3.0 * (n - 1) ** 2 / ((n - 2) * (n - 3))
        )
    else:
        excess_kurtosis = 0.0

    return PerformanceMetrics(
        strategy_id=str(df["strategy_id"].iloc[0]),
        start_date=df["date"].iloc[0],
        end_date=df["date"].iloc[-1],
        trading_days=n,
        total_return_pct=round(total_ret * 100.0, 4),
        annualised_return_pct=round(annualised_ret * 100.0, 4),
        annualised_volatility_pct=round(sigma_annual * 100.0, 4),
        sharpe_ratio=round(sharpe, 4),
        sortino_ratio=round(sortino, 4),
        calmar_ratio=round(calmar, 4),
        max_drawdown_pct=round(max_dd * 100.0, 4),
        max_drawdown_duration_days=max_dur,
        current_drawdown_pct=round(current_dd * 100.0, 4),
        win_rate_pct=round(win_rate * 100.0, 2),
        avg_win_pct=round(avg_win * 100.0, 4),
        avg_loss_pct=round(avg_loss * 100.0, 4),
        profit_factor=round(profit_factor, 4) if profit_factor != float("inf") else profit_factor,
        skewness=round(skewness, 4),
        excess_kurtosis=round(excess_kurtosis, 4),
    )


# ── Risk ──────────────────────────────────────────────────────────────────────


class RiskAttribution(BaseModel):
    strategy_id: str
    date: date
    total_risk: float = Field(description="Annualised volatility (% of NAV)")
    factor_contributions: dict[str, float] = Field(
        description="Each factor's contribution to total risk (% of NAV)"
    )
    residual_risk: float = Field(description="Idiosyncratic/unexplained risk")

"""PnL History MCP Server.

Exposes analytical tools over the synthetic PnL time series:

  get_daily_pnl           — raw daily P&L and return series
  get_cumulative_pnl      — cumulative return series (indexed to 0 at start_date)
  get_performance_metrics — full risk-adjusted metrics (Sharpe, Sortino, Calmar,
                            max-drawdown, win-rate, skewness, excess kurtosis, …)
  get_correlation_matrix  — pairwise return correlations across strategies
  get_drawdown_periods    — every drawdown episode with depth, duration, recovery
  get_portfolio_metrics   — blended metrics for a weighted basket of strategies
  get_stress_test         — cross-strategy performance during a specific window

Plus utility tools:
  get_latest_pnl      — most recent single snapshot
  get_top_performers  — cross-strategy ranking by recent PnL

Run standalone:
    python -m mcp_servers.pnl_history.server
"""
from __future__ import annotations

import json
import logging
from datetime import date
from typing import Any

import numpy as np

logging.getLogger("mcp").setLevel(logging.WARNING)

from mcp.server.fastmcp import FastMCP

from shared import data_store
from shared.models import PnLRecord, compute_metrics

mcp = FastMCP(
    "pnl-history",
    instructions=(
        "Provides profit-and-loss history and risk-adjusted performance analytics "
        "for investment strategies.  All strategies have 3+ years of synthetic daily data "
        "with realistic Sharpe ratios (0.3 – 2.1), volatility levels, and drawdown profiles.\n\n"
        "Primary tools:\n"
        "  get_daily_pnl           — daily P&L series for a date range\n"
        "  get_cumulative_pnl      — cumulative return series (rebased to 0 at start)\n"
        "  get_performance_metrics — full risk-adjusted metrics (Sharpe, max-DD, …)\n\n"
        "Portfolio tools:\n"
        "  get_correlation_matrix — pairwise return correlations\n"
        "  get_drawdown_periods   — list every drawdown episode for a strategy\n"
        "  get_portfolio_metrics  — metrics for a weighted basket of strategies\n"
        "  get_stress_test        — cross-strategy returns during a stress window\n\n"
        "Utility tools:\n"
        "  get_latest_pnl      — latest single-day snapshot\n"
        "  get_top_performers  — cross-strategy ranking by recent total PnL\n"
    ),
)

# ── helpers ───────────────────────────────────────────────────────────────────


def _error(message: str, **extra: Any) -> str:
    return json.dumps({"error": message, **extra}, indent=2)


def _parse_date(s: str, field: str) -> date | str:
    """Try to parse an ISO date string; return an error message on failure."""
    try:
        return date.fromisoformat(s.strip())
    except (ValueError, AttributeError):
        return f"Invalid {field} '{s}'. Expected ISO 8601 format: YYYY-MM-DD."


def _resolve_range(
    strategy_id: str,
    start_date: str | None,
    end_date: str | None,
) -> tuple[list[PnLRecord], str | None]:
    """Fetch records for a strategy over an optional date range.

    Returns ``(records, error_string)``; *error_string* is ``None`` on success.
    """
    start = end = None
    if start_date:
        parsed = _parse_date(start_date, "start_date")
        if isinstance(parsed, str):
            return [], parsed
        start = parsed
    if end_date:
        parsed = _parse_date(end_date, "end_date")
        if isinstance(parsed, str):
            return [], parsed
        end = parsed
    if start and end and start > end:
        return [], f"start_date ({start}) must be ≤ end_date ({end})."

    records = data_store.get_pnl(strategy_id.strip(), start, end)
    if not records:
        hint = "Use list_strategies() in the strategy-metadata server to browse valid IDs."
        return [], f"No PnL data found for strategy '{strategy_id}'. {hint}"
    return records, None


# ── Tool 1: get_daily_pnl ─────────────────────────────────────────────────────


@mcp.tool(
    description=(
        "Return the daily P&L series for a strategy over a date range. "
        "Dates must be ISO 8601 (YYYY-MM-DD). Both start_date and end_date are optional; "
        "omitting them returns the full history (~820 trading days). "
        "Each record contains: date, daily_pnl (USD millions), return_pct (%), "
        "cumulative_pnl (USD millions from series start), nav (USD millions)."
    )
)
def get_daily_pnl(
    strategy_id: str,
    start_date: str | None = None,
    end_date: str | None = None,
) -> str:
    """Retrieve the raw daily P&L time series for one strategy.

    Parameters
    ----------
    strategy_id:
        Strategy code ID, e.g. ``"FUT_RATES_TREND_001"``.
    start_date:
        First date to include (ISO 8601).  If omitted, starts from series inception.
    end_date:
        Last date to include (ISO 8601).  If omitted, ends at latest available date.

    Returns
    -------
    JSON object with keys:
      strategy_id, start_date, end_date, trading_days, total_pnl_usd_mm,
      records (array of date / daily_pnl / return_pct / cumulative_pnl / nav).
    """
    records, err = _resolve_range(strategy_id, start_date, end_date)
    if err:
        return _error(err)

    total_pnl = sum(r.daily_pnl for r in records)
    return json.dumps(
        {
            "strategy_id": strategy_id,
            "start_date": records[0].date.isoformat(),
            "end_date": records[-1].date.isoformat(),
            "trading_days": len(records),
            "total_pnl_usd_mm": round(total_pnl, 4),
            "records": [
                {
                    "date": r.date.isoformat(),
                    "daily_pnl": r.daily_pnl,
                    "return_pct": r.return_pct,
                    "cumulative_pnl": r.cumulative_pnl,
                    "nav": r.nav,
                }
                for r in records
            ],
        },
        indent=2,
    )


# ── Tool 2: get_cumulative_pnl ────────────────────────────────────────────────


@mcp.tool(
    description=(
        "Return the cumulative return series for a strategy, rebased to 0% at "
        "start_date (i.e. 'what is my return if I invested at the start of this period?'). "
        "Dates are ISO 8601. Each record contains date and cumulative_return_pct. "
        "Also returns peak_return_pct, max_drawdown_pct, and terminal_return_pct."
    )
)
def get_cumulative_pnl(
    strategy_id: str,
    start_date: str | None = None,
    end_date: str | None = None,
) -> str:
    """Return the cumulative return series rebased to the start of the requested window.

    The series answers: "if I had invested $1 at the first trading day in the
    requested window, what is my cumulative gain/loss on each subsequent day?"

    Formally for day t:
        cumulative_return(t) = [∏ᵢ₌₀ᵗ (1 + rᵢ/100)] − 1, expressed as %

    Parameters
    ----------
    strategy_id:
        Strategy code ID.
    start_date:
        ISO 8601.  The series is rebased to 0 at this date.
    end_date:
        ISO 8601.

    Returns
    -------
    JSON object with keys:
      strategy_id, start_date, end_date, trading_days,
      terminal_return_pct, peak_return_pct, max_drawdown_pct,
      series (array of date / cumulative_return_pct / daily_return_pct).
    """
    records, err = _resolve_range(strategy_id, start_date, end_date)
    if err:
        return _error(err)

    series = []
    growth = 1.0
    peak_growth = 1.0
    max_dd_pct = 0.0

    for r in records:
        growth *= 1.0 + r.return_pct / 100.0
        cum_ret_pct = (growth - 1.0) * 100.0
        if growth > peak_growth:
            peak_growth = growth
        dd = (growth - peak_growth) / peak_growth * 100.0
        if dd < max_dd_pct:
            max_dd_pct = dd
        series.append(
            {
                "date": r.date.isoformat(),
                "cumulative_return_pct": round(cum_ret_pct, 4),
                "daily_return_pct": r.return_pct,
            }
        )

    return json.dumps(
        {
            "strategy_id": strategy_id,
            "start_date": records[0].date.isoformat(),
            "end_date": records[-1].date.isoformat(),
            "trading_days": len(records),
            "terminal_return_pct": round((growth - 1.0) * 100.0, 4),
            "peak_return_pct": round((peak_growth - 1.0) * 100.0, 4),
            "max_drawdown_pct": round(max_dd_pct, 4),
            "series": series,
        },
        indent=2,
    )


# ── Tool 3: get_performance_metrics ──────────────────────────────────────────


@mcp.tool(
    description=(
        "Compute comprehensive risk-adjusted performance metrics for a strategy "
        "over its full history (or a custom date range). Metrics include: "
        "Sharpe ratio, Sortino ratio, Calmar ratio, annualised return, "
        "annualised volatility, max drawdown (% and duration in days), "
        "current drawdown, win rate, avg win/loss, profit factor, "
        "return distribution skewness, and excess kurtosis. "
        "All formulae are computed from scratch — no external finance library."
    )
)
def get_performance_metrics(
    strategy_id: str,
    start_date: str | None = None,
    end_date: str | None = None,
    risk_free_rate: float = 0.0,
) -> str:
    """Compute full performance metrics for a strategy.

    Parameters
    ----------
    strategy_id:
        Strategy code ID, e.g. ``"EQLS_US_MOM_001"``.
    start_date:
        ISO 8601.  If omitted, uses the start of available history.
    end_date:
        ISO 8601.  If omitted, uses the end of available history.
    risk_free_rate:
        Annualised risk-free rate as a decimal (e.g. ``0.05`` for 5%).
        Enters the Sharpe and Sortino numerators.  Default: ``0.0``.

    Returns
    -------
    JSON object containing all :class:`PerformanceMetrics` fields.
    On failure: JSON with ``"error"`` key.
    """
    records, err = _resolve_range(strategy_id, start_date, end_date)
    if err:
        return _error(err)

    if len(records) < 2:
        return _error(
            f"Strategy '{strategy_id}' has only {len(records)} record in the requested "
            "window; need at least 2 to compute metrics."
        )

    try:
        metrics = compute_metrics(records, risk_free_rate=risk_free_rate)
    except Exception as exc:
        return _error(f"Metric computation failed: {exc}")

    return metrics.model_dump_json(indent=2)


# ── Utility tools (CLI compatibility) ────────────────────────────────────────


@mcp.tool(
    description="Return the most recent daily PnL snapshot for a strategy."
)
def get_latest_pnl(strategy_id: str) -> str:
    """Retrieve the single most recent PnL record for a strategy.

    Parameters
    ----------
    strategy_id:
        Strategy code ID.

    Returns
    -------
    JSON of the latest :class:`PnLRecord`, or ``{"error": ...}`` if not found.
    """
    record = data_store.get_latest_pnl(strategy_id.strip())
    if record is None:
        return _error(f"No PnL data found for strategy '{strategy_id}'.")
    return record.model_dump_json(indent=2)


@mcp.tool(
    description=(
        "Rank strategies by total PnL over the last N calendar days. "
        "Returns strategy_id, name, and total_pnl for the top performers. "
        "Default: top 5 over the last 30 calendar days."
    )
)
def get_top_performers(n: int = 5, lookback_days: int = 30) -> str:
    """Return the top-n strategies ranked by total PnL over a lookback window.

    Parameters
    ----------
    n:
        Number of strategies to return (default 5).
    lookback_days:
        Calendar day lookback window (default 30).

    Returns
    -------
    JSON with keys ``lookback_days`` and ``top_performers`` (array of dicts).
    """
    performers = data_store.get_top_performers(n=n, lookback_days=lookback_days)
    return json.dumps(
        {"lookback_days": lookback_days, "top_performers": performers},
        indent=2,
    )


# ── Tool 4: get_correlation_matrix ───────────────────────────────────────────


@mcp.tool(
    description=(
        "Compute pairwise return correlations across strategies over a date range. "
        "strategy_ids is an optional list of strategy code IDs; omit to include all 20. "
        "Returns a symmetric correlation matrix, the five most correlated pairs, "
        "and the five least correlated (most diversifying) pairs. "
        "Useful for portfolio construction and diversification analysis."
    )
)
def get_correlation_matrix(
    strategy_ids: list[str] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> str:
    """Compute pairwise Pearson correlations of daily returns across strategies.

    Parameters
    ----------
    strategy_ids:
        Subset of strategy code IDs to include.  If omitted, all 20 strategies
        are used.  Unknown IDs are silently skipped.
    start_date:
        ISO 8601.  Filters the date window used for correlation computation.
    end_date:
        ISO 8601.

    Returns
    -------
    JSON object with:
      strategies      — list of strategy IDs included
      trading_days    — number of common trading days used
      matrix          — nested dict {id_a: {id_b: correlation}}
      most_correlated   — top 5 pairs by correlation (sorted descending)
      least_correlated  — bottom 5 pairs by correlation (most diversifying)
    """
    start = end = None
    if start_date:
        parsed = _parse_date(start_date, "start_date")
        if isinstance(parsed, str):
            return _error(parsed)
        start = parsed
    if end_date:
        parsed = _parse_date(end_date, "end_date")
        if isinstance(parsed, str):
            return _error(parsed)
        end = parsed

    # Resolve which strategies to include
    if strategy_ids:
        ids = [s.strip() for s in strategy_ids if s.strip()]
    else:
        ids = [s.id for s in data_store.get_all_strategies()]

    # Build a {date: {strategy_id: return_pct}} mapping
    series: dict[str, list[tuple[date, float]]] = {}
    for sid in ids:
        records = data_store.get_pnl(sid, start, end)
        if records:
            series[sid] = [(r.date, r.return_pct) for r in records]

    if len(series) < 2:
        return _error(
            "Need at least 2 strategies with data to compute correlations.",
            found=list(series.keys()),
        )

    # Find common trading days (inner join)
    date_sets = [set(d for d, _ in v) for v in series.values()]
    common_dates = sorted(date_sets[0].intersection(*date_sets[1:]))

    if len(common_dates) < 10:
        return _error(
            f"Only {len(common_dates)} common trading days found; need at least 10.",
        )

    # Build return matrix aligned to common dates
    included = sorted(series.keys())
    date_index = {d: i for i, d in enumerate(common_dates)}
    ret_matrix: dict[str, np.ndarray] = {}
    for sid in included:
        arr = np.zeros(len(common_dates))
        for d, r in series[sid]:
            if d in date_index:
                arr[date_index[d]] = r
        ret_matrix[sid] = arr

    # Compute pairwise correlations
    corr: dict[str, dict[str, float]] = {sid: {} for sid in included}
    pairs: list[tuple[float, str, str]] = []
    for i, a in enumerate(included):
        for j, b in enumerate(included):
            if i == j:
                corr[a][b] = 1.0
            elif j > i:
                c = float(np.corrcoef(ret_matrix[a], ret_matrix[b])[0, 1])
                c = round(c, 4)
                corr[a][b] = c
                corr[b][a] = c
                pairs.append((c, a, b))

    pairs.sort(key=lambda x: x[0], reverse=True)
    most_corr = [{"strategy_a": a, "strategy_b": b, "correlation": c}
                 for c, a, b in pairs[:5]]
    least_corr = [{"strategy_a": a, "strategy_b": b, "correlation": c}
                  for c, a, b in pairs[-5:]]

    return json.dumps(
        {
            "strategies": included,
            "strategy_count": len(included),
            "trading_days": len(common_dates),
            "start_date": common_dates[0].isoformat(),
            "end_date": common_dates[-1].isoformat(),
            "matrix": corr,
            "most_correlated": most_corr,
            "least_correlated": least_corr,
        },
        indent=2,
    )


# ── Tool 5: get_drawdown_periods ──────────────────────────────────────────────


@mcp.tool(
    description=(
        "List every distinct drawdown episode for a strategy: when it started, "
        "when it reached its trough, when (and if) it recovered, how deep it fell (%), "
        "and how long it lasted. Episodes shallower than min_depth_pct are excluded. "
        "Default min_depth_pct is 1.0 (i.e. only show drawdowns of 1%+). "
        "recovery_date is null if the strategy is still in that drawdown."
    )
)
def get_drawdown_periods(
    strategy_id: str,
    start_date: str | None = None,
    end_date: str | None = None,
    min_depth_pct: float = 1.0,
) -> str:
    """Identify and characterise all drawdown episodes for a strategy.

    Parameters
    ----------
    strategy_id:
        Strategy code ID.
    start_date / end_date:
        Optional ISO 8601 date window.
    min_depth_pct:
        Minimum drawdown depth (%) to include in the results.  Default: 1.0.

    Returns
    -------
    JSON object with:
      strategy_id, total_episodes, deepest_pct, longest_days,
      periods (array of start_date / trough_date / recovery_date /
               depth_pct / duration_days / recovered).
    """
    records, err = _resolve_range(strategy_id, start_date, end_date)
    if err:
        return _error(err)

    # Build equity curve (growth factors, start = 1.0)
    returns = [r.return_pct / 100.0 for r in records]
    dates = [r.date for r in records]
    equity = np.cumprod(np.array([1.0 + r for r in returns]))

    periods: list[dict[str, Any]] = []
    peak_val = equity[0]
    peak_idx = 0
    in_dd = False
    trough_val = equity[0]
    trough_idx = 0
    dd_start_idx = 0

    for i in range(len(equity)):
        if equity[i] > peak_val:
            if in_dd:
                # Drawdown ended — record episode
                depth = (trough_val - peak_val) / peak_val * 100.0
                if abs(depth) >= min_depth_pct:
                    periods.append({
                        "start_date":     dates[dd_start_idx].isoformat(),
                        "trough_date":    dates[trough_idx].isoformat(),
                        "recovery_date":  dates[i].isoformat(),
                        "depth_pct":      round(depth, 4),
                        "duration_days":  i - dd_start_idx,
                        "recovered":      True,
                    })
                in_dd = False
            peak_val = equity[i]
            peak_idx = i
        elif equity[i] < peak_val:
            if not in_dd:
                in_dd = True
                dd_start_idx = peak_idx
                trough_val = equity[i]
                trough_idx = i
            elif equity[i] < trough_val:
                trough_val = equity[i]
                trough_idx = i

    # If still in drawdown at the end of the series
    if in_dd:
        depth = (trough_val - peak_val) / peak_val * 100.0
        if abs(depth) >= min_depth_pct:
            periods.append({
                "start_date":    dates[dd_start_idx].isoformat(),
                "trough_date":   dates[trough_idx].isoformat(),
                "recovery_date": None,
                "depth_pct":     round(depth, 4),
                "duration_days": len(equity) - 1 - dd_start_idx,
                "recovered":     False,
            })

    periods.sort(key=lambda p: p["depth_pct"])  # deepest first

    deepest = periods[0]["depth_pct"] if periods else 0.0
    longest = max((p["duration_days"] for p in periods), default=0)

    return json.dumps(
        {
            "strategy_id":    strategy_id,
            "total_episodes": len(periods),
            "deepest_pct":    round(deepest, 4),
            "longest_days":   longest,
            "min_depth_filter_pct": min_depth_pct,
            "periods": periods,
        },
        indent=2,
    )


# ── Tool 6: get_portfolio_metrics ─────────────────────────────────────────────


@mcp.tool(
    description=(
        "Compute risk-adjusted performance metrics for a weighted basket of strategies. "
        "strategy_ids and weights are parallel lists (must be the same length). "
        "Weights do not need to sum to 1 — they are normalised internally. "
        "The blended portfolio's daily returns are the weighted average of constituent returns "
        "on each common trading day. Full metrics (Sharpe, Sortino, drawdown, etc.) are returned."
    )
)
def get_portfolio_metrics(
    strategy_ids: list[str],
    weights: list[float],
    start_date: str | None = None,
    end_date: str | None = None,
    risk_free_rate: float = 0.0,
) -> str:
    """Blend strategies into a portfolio and compute its performance metrics.

    Parameters
    ----------
    strategy_ids:
        Ordered list of strategy code IDs, e.g. ``["EQLS_US_MOM_001", "FX_CARRY_G10_001"]``.
    weights:
        Parallel list of portfolio weights.  Normalised to sum to 1 internally.
        E.g. ``[0.6, 0.4]``.
    start_date / end_date:
        Optional ISO 8601 date window.
    risk_free_rate:
        Annualised risk-free rate as a decimal.  Default: ``0.0``.

    Returns
    -------
    JSON with portfolio-level PerformanceMetrics plus a ``holdings`` breakdown
    showing each strategy's normalised weight.
    On failure: JSON with ``"error"`` key.
    """
    if not strategy_ids:
        return _error("strategy_ids must be a non-empty list.")
    if len(strategy_ids) != len(weights):
        return _error(
            f"strategy_ids ({len(strategy_ids)}) and weights ({len(weights)}) "
            "must have the same length."
        )
    if any(w < 0 for w in weights):
        return _error("All weights must be non-negative.")
    total_w = sum(weights)
    if total_w <= 0:
        return _error("Weights must sum to a positive number.")

    start = end = None
    if start_date:
        parsed = _parse_date(start_date, "start_date")
        if isinstance(parsed, str):
            return _error(parsed)
        start = parsed
    if end_date:
        parsed = _parse_date(end_date, "end_date")
        if isinstance(parsed, str):
            return _error(parsed)
        end = parsed

    norm_weights = [w / total_w for w in weights]

    # Fetch returns per strategy
    series: dict[str, dict[date, float]] = {}
    for sid in strategy_ids:
        records = data_store.get_pnl(sid.strip(), start, end)
        if not records:
            return _error(f"No PnL data found for strategy '{sid}'.")
        series[sid] = {r.date: r.return_pct for r in records}

    # Inner join on common trading days
    date_sets = [set(d) for d in series.values()]
    common_dates = sorted(date_sets[0].intersection(*date_sets[1:]))
    if len(common_dates) < 2:
        return _error(
            f"Only {len(common_dates)} common trading day(s) found across strategies."
        )

    # Build blended return series and synthetic PnLRecords
    blended_records: list[PnLRecord] = []
    nav = 100.0
    cumulative_pnl = 0.0
    for d in common_dates:
        ret_pct = sum(
            norm_weights[i] * series[sid][d]
            for i, sid in enumerate(strategy_ids)
        )
        daily_pnl = nav * ret_pct / 100.0
        nav += daily_pnl
        cumulative_pnl += daily_pnl
        blended_records.append(PnLRecord(
            strategy_id="PORTFOLIO",
            date=d,
            daily_pnl=round(daily_pnl, 6),
            cumulative_pnl=round(cumulative_pnl, 6),
            nav=round(max(nav, 0.0), 6),
            return_pct=round(ret_pct, 8),
        ))

    try:
        metrics = compute_metrics(blended_records, risk_free_rate=risk_free_rate)
    except Exception as exc:
        return _error(f"Metric computation failed: {exc}")

    payload = json.loads(metrics.model_dump_json())
    payload["strategy_id"] = "PORTFOLIO"
    payload["holdings"] = [
        {"strategy_id": sid, "weight": round(norm_weights[i], 6)}
        for i, sid in enumerate(strategy_ids)
    ]
    return json.dumps(payload, indent=2)


# ── Tool 7: get_stress_test ───────────────────────────────────────────────────


@mcp.tool(
    description=(
        "Show how every strategy (or a given subset) performed during a specific "
        "date window, sorted from worst to best cumulative return. "
        "Useful for questions like 'how did the book hold up during the March selloff?' "
        "Both start_date and end_date are required ISO 8601 dates. "
        "strategy_ids is an optional list; omit to test all 20 strategies."
    )
)
def get_stress_test(
    start_date: str,
    end_date: str,
    strategy_ids: list[str] | None = None,
) -> str:
    """Cross-strategy performance during a defined stress window.

    Parameters
    ----------
    start_date:
        ISO 8601 — first day of the stress period.
    end_date:
        ISO 8601 — last day of the stress period.
    strategy_ids:
        Optional subset of strategy IDs.  Defaults to all 20.

    Returns
    -------
    JSON with:
      start_date, end_date, trading_days,
      results (array sorted worst→best by cumulative_return_pct):
        strategy_id, name, strategy_type, status,
        cumulative_return_pct, max_drawdown_pct, trading_days
    """
    s_parsed = _parse_date(start_date, "start_date")
    if isinstance(s_parsed, str):
        return _error(s_parsed)
    e_parsed = _parse_date(end_date, "end_date")
    if isinstance(e_parsed, str):
        return _error(e_parsed)
    if s_parsed > e_parsed:
        return _error(f"start_date ({s_parsed}) must be ≤ end_date ({e_parsed}).")

    # Strategy universe
    all_strats = {s.id: s for s in data_store.get_all_strategies()}
    if strategy_ids:
        ids = [s.strip() for s in strategy_ids if s.strip()]
        unknown = [sid for sid in ids if sid not in all_strats]
        if unknown:
            return _error(f"Unknown strategy IDs: {unknown}")
    else:
        ids = list(all_strats.keys())

    results = []
    for sid in ids:
        records = data_store.get_pnl(sid, s_parsed, e_parsed)
        if not records:
            continue
        growth = 1.0
        peak = 1.0
        max_dd = 0.0
        for r in records:
            growth *= 1.0 + r.return_pct / 100.0
            if growth > peak:
                peak = growth
            dd = (growth - peak) / peak * 100.0
            if dd < max_dd:
                max_dd = dd
        strat = all_strats[sid]
        results.append({
            "strategy_id":           sid,
            "name":                  strat.name,
            "strategy_type":         strat.strategy_type,
            "status":                strat.status,
            "cumulative_return_pct": round((growth - 1.0) * 100.0, 4),
            "max_drawdown_pct":      round(max_dd, 4),
            "trading_days":          len(records),
        })

    results.sort(key=lambda x: x["cumulative_return_pct"])  # worst first
    trading_days = results[0]["trading_days"] if results else 0

    return json.dumps(
        {
            "start_date":    start_date,
            "end_date":      end_date,
            "trading_days":  trading_days,
            "strategy_count": len(results),
            "results":       results,
        },
        indent=2,
    )


# ── Legacy tool (kept for backward-compat) ───────────────────────────────────


@mcp.tool(
    description=(
        "Retrieve daily PnL records with a basic drawdown and performance summary. "
        "For the full metric suite, prefer get_performance_metrics."
    )
)
def get_pnl_history(
    strategy_id: str,
    start_date: str | None = None,
    end_date: str | None = None,
) -> str:
    """Legacy tool — wraps get_daily_pnl with a basic max-drawdown computation."""
    records, err = _resolve_range(strategy_id, start_date, end_date)
    if err:
        return _error(err)

    total_pnl = sum(r.daily_pnl for r in records)
    peak = records[0].cumulative_pnl
    max_dd = 0.0
    for r in records:
        if r.cumulative_pnl > peak:
            peak = r.cumulative_pnl
        dd = peak - r.cumulative_pnl
        if dd > max_dd:
            max_dd = dd

    return json.dumps(
        {
            "strategy_id": strategy_id,
            "record_count": len(records),
            "total_pnl": round(total_pnl, 4),
            "max_drawdown": round(max_dd, 4),
            "records": [r.model_dump(mode="json") for r in records],
        },
        indent=2,
    )


@mcp.tool(
    description="Compute annualised return, volatility, and Sharpe ratio over a date range."
)
def performance_summary(
    strategy_id: str,
    start_date: str,
    end_date: str,
) -> str:
    """Lightweight performance summary (legacy tool; prefer get_performance_metrics)."""
    records, err = _resolve_range(strategy_id, start_date, end_date)
    if err:
        return _error(err)

    returns = [r.return_pct for r in records]
    n = len(returns)
    avg = sum(returns) / n
    variance = sum((r - avg) ** 2 for r in returns) / n
    std = variance ** 0.5
    ann_return = avg * 252
    sharpe = (ann_return / (std * (252 ** 0.5))) if std > 0 else 0.0

    return json.dumps(
        {
            "strategy_id": strategy_id,
            "start_date": start_date,
            "end_date": end_date,
            "trading_days": n,
            "total_pnl": round(sum(r.daily_pnl for r in records), 4),
            "avg_daily_return_pct": round(avg, 6),
            "annualised_return_pct": round(ann_return, 4),
            "annualised_volatility_pct": round(std * (252 ** 0.5), 4),
            "sharpe_ratio": round(sharpe, 4),
        },
        indent=2,
    )


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    mcp.run()

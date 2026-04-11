"""PnL History MCP Server.

Exposes three primary analytical tools over the synthetic PnL time series:

  get_daily_pnl           — raw daily P&L and return series
  get_cumulative_pnl      — cumulative return series (indexed to 0 at start_date)
  get_performance_metrics — full risk-adjusted metrics (Sharpe, Sortino, Calmar,
                            max-drawdown, win-rate, skewness, excess kurtosis, …)

Plus two utility tools that the CLI depends on:
  get_latest_pnl   — most recent single snapshot
  get_top_performers — cross-strategy ranking by recent PnL

Run standalone:
    python -m mcp_servers.pnl_history.server
"""
from __future__ import annotations

import json
import logging
import sys
from datetime import date
from pathlib import Path
from typing import Any

logging.getLogger("mcp").setLevel(logging.WARNING)

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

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

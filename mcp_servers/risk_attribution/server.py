"""Risk Attribution MCP Server.

Exposes factor-based risk decomposition for each investment strategy.

Risk factors modelled: market_beta, sector_rotation, rates_duration,
fx_exposure, credit_spread (plus residual idiosyncratic risk).

Run:
    python -m mcp_servers.risk_attribution.server
"""
from __future__ import annotations

import json
import logging
import sys
from datetime import date
from pathlib import Path

logging.getLogger("mcp").setLevel(logging.WARNING)

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from mcp.server.fastmcp import FastMCP

from shared import data_store

AVAILABLE_FACTORS = [
    "market_beta",
    "sector_rotation",
    "rates_duration",
    "fx_exposure",
    "credit_spread",
]

mcp = FastMCP(
    "risk-attribution",
    instructions=(
        "Provides factor-based risk attribution for investment strategies. "
        "Use get_risk_attribution for a strategy's latest or historical risk breakdown, "
        "get_factor_exposure to see which strategies are most exposed to a given factor, "
        "and list_risk_factors to see what factors are available."
    ),
)


@mcp.tool(
    description=(
        "Get the risk attribution breakdown for a strategy. Returns total annualised "
        "volatility and each factor's contribution (% of NAV). If snapshot_date is omitted, "
        "returns the most recent available snapshot."
    )
)
def get_risk_attribution(
    strategy_id: str,
    snapshot_date: str | None = None,
) -> str:
    snap = date.fromisoformat(snapshot_date) if snapshot_date else None
    result = data_store.get_risk_attribution(strategy_id, snap)
    if result is None:
        msg = f"No risk attribution data found for strategy '{strategy_id}'"
        if snapshot_date:
            msg += f" on {snapshot_date}"
        return json.dumps({"error": msg + "."})
    return result.model_dump_json(indent=2)


@mcp.tool(
    description=(
        "Show each strategy's latest exposure to a specific risk factor, ranked from "
        f"highest to lowest. Available factors: {', '.join(AVAILABLE_FACTORS)}."
    )
)
def get_factor_exposure(factor_name: str) -> str:
    if factor_name not in AVAILABLE_FACTORS:
        return json.dumps(
            {
                "error": f"Unknown factor '{factor_name}'.",
                "available_factors": AVAILABLE_FACTORS,
            }
        )
    exposures = data_store.get_factor_exposure(factor_name)
    return json.dumps(
        {"factor": factor_name, "strategy_count": len(exposures), "exposures": exposures},
        indent=2,
    )


@mcp.tool(description="List the risk factors used in the attribution model.")
def list_risk_factors() -> str:
    return json.dumps(
        {
            "factors": AVAILABLE_FACTORS,
            "note": (
                "Each factor contribution is measured as annualised volatility "
                "attributable to that factor (% of NAV). 'residual_risk' captures "
                "idiosyncratic risk not explained by these factors."
            ),
        },
        indent=2,
    )


@mcp.tool(
    description=(
        "Compare the risk profiles of two strategies side by side, showing "
        "factor contributions and total risk for each."
    )
)
def compare_risk(strategy_id_a: str, strategy_id_b: str) -> str:
    ra_a = data_store.get_risk_attribution(strategy_id_a)
    ra_b = data_store.get_risk_attribution(strategy_id_b)

    def _fmt(ra):
        if ra is None:
            return None
        return {
            "as_of": ra.date.isoformat(),
            "total_risk": ra.total_risk,
            "factor_contributions": ra.factor_contributions,
            "residual_risk": ra.residual_risk,
        }

    return json.dumps(
        {
            strategy_id_a: _fmt(ra_a) or {"error": "Not found"},
            strategy_id_b: _fmt(ra_b) or {"error": "Not found"},
        },
        indent=2,
    )


@mcp.resource("risk://factors")
def risk_factors_resource() -> str:
    """Resource: list of available risk factors."""
    return json.dumps(AVAILABLE_FACTORS)


if __name__ == "__main__":
    mcp.run()

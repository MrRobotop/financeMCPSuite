"""Strategy Metadata MCP Server.

Exposes three tools for querying investment strategy metadata stored in the
shared SQLite data store.  All tools return structured JSON and handle errors
(unknown IDs, empty result sets, invalid filter values) gracefully.

Run standalone:
    python -m mcp_servers.strategy_metadata.server

Register with Claude Desktop (claude_desktop_config.json):
    {
      "strategy-metadata": {
        "command": "/path/to/.venv/bin/python",
        "args": ["-m", "mcp_servers.strategy_metadata.server"],
        "cwd": "/path/to/finance-mcp-suite"
      }
    }
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any

logging.getLogger("mcp").setLevel(logging.WARNING)

# Ensure the project root is on sys.path when run directly.
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from mcp.server.fastmcp import FastMCP

from shared import data_store
from shared.models import StrategyStatus, StrategyType

# ---------------------------------------------------------------------------
# Allowed filter values (used for input validation)
# ---------------------------------------------------------------------------

_VALID_STATUSES: frozenset[str] = frozenset({"live", "paper", "retired", "all"})
_VALID_TYPES: frozenset[str] = frozenset({"equity", "futures", "fx", "all"})

# ---------------------------------------------------------------------------
# Server definition
# ---------------------------------------------------------------------------

mcp = FastMCP(
    "strategy-metadata",
    instructions=(
        "Provides metadata about the firm's quantitative investment strategies. "
        "Use `get_strategy` for a quick summary of one strategy by its code ID, "
        "`list_strategies` to browse and filter the full catalogue with aggregate stats, "
        "and `get_strategy_metadata` for the complete specification of a single strategy "
        "(universe, rebalance frequency, inception date, description)."
    ),
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _error(message: str, **extra: Any) -> str:
    """Return a JSON-encoded error envelope."""
    return json.dumps({"error": message, **extra}, indent=2)


def _ok(**fields: Any) -> str:
    """Return a JSON-encoded success payload."""
    return json.dumps(fields, indent=2, default=str)


# ---------------------------------------------------------------------------
# Tool: get_strategy
# ---------------------------------------------------------------------------


@mcp.tool(
    description=(
        "Return a concise summary for a single strategy: name, strategy type "
        "(equity | futures | fx), creation date, AUM in USD millions, operational "
        "status (live | paper | retired), and the author/PM. "
        "Pass the strategy's code ID, e.g. 'EQLS_US_MOM_001' or 'FX_CARRY_ASIA_003'."
    )
)
def get_strategy(strategy_id: str) -> str:
    """Retrieve core fields for one strategy by its code ID.

    Parameters
    ----------
    strategy_id:
        The unique code identifier of the strategy (e.g. ``"EQLS_US_MOM_001"``).
        IDs are case-sensitive.

    Returns
    -------
    JSON object with keys: id, name, strategy_type, creation_date,
    aum_millions, status, author.
    On failure: JSON object with key ``"error"`` and a descriptive message.
    """
    if not strategy_id or not strategy_id.strip():
        return _error("strategy_id must be a non-empty string.")

    strategy = data_store.get_strategy(strategy_id.strip())

    if strategy is None:
        # Surface the available IDs so the caller can self-correct.
        all_ids = sorted(s.id for s in data_store.get_all_strategies())
        return _error(
            f"Strategy '{strategy_id}' not found.",
            hint="Use list_strategies() to see valid IDs.",
            available_ids=all_ids,
        )

    return _ok(
        id=strategy.id,
        name=strategy.name,
        strategy_type=strategy.strategy_type,
        creation_date=strategy.creation_date,
        aum_millions=strategy.aum_millions,
        status=strategy.status,
        author=strategy.author,
    )


# ---------------------------------------------------------------------------
# Tool: list_strategies
# ---------------------------------------------------------------------------


@mcp.tool(
    description=(
        "List investment strategies with optional filtering by operational status "
        "and/or asset class. Returns each strategy's summary fields plus aggregate "
        "statistics (total AUM, counts by status and type). "
        "status values: 'live', 'paper', 'retired', 'all' (default). "
        "asset_class values: 'equity', 'futures', 'fx', 'all' (default)."
    )
)
def list_strategies(
    status: str = "all",
    asset_class: str = "all",
) -> str:
    """List strategies with optional status and asset-class filters.

    Parameters
    ----------
    status:
        Filter by operational status.  Accepted values: ``"live"``, ``"paper"``,
        ``"retired"``, ``"all"`` (default).
    asset_class:
        Filter by strategy type / asset class.  Accepted values: ``"equity"``,
        ``"futures"``, ``"fx"``, ``"all"`` (default).

    Returns
    -------
    JSON object with keys:
      - filters_applied: the effective filter values used
      - total_matched: number of strategies returned
      - total_aum_millions: sum of AUM across matched strategies
      - count_by_status: breakdown by status
      - count_by_type: breakdown by strategy type
      - strategies: list of summary objects (id, name, type, creation_date,
        aum_millions, status, author)

    On failure: JSON object with key ``"error"``.
    """
    status = status.strip().lower()
    asset_class = asset_class.strip().lower()

    # ── validate inputs ───────────────────────────────────────────────────────
    if status not in _VALID_STATUSES:
        return _error(
            f"Invalid status '{status}'.",
            valid_values=sorted(_VALID_STATUSES),
        )
    if asset_class not in _VALID_TYPES:
        return _error(
            f"Invalid asset_class '{asset_class}'.",
            valid_values=sorted(_VALID_TYPES),
        )

    summaries, stats = data_store.list_strategies_filtered(
        status=status,
        strategy_type=asset_class,
    )

    if not summaries:
        return _ok(
            filters_applied={"status": status, "asset_class": asset_class},
            total_matched=0,
            total_aum_millions=0.0,
            count_by_status={},
            count_by_type={},
            strategies=[],
            message=(
                f"No strategies matched status='{status}', asset_class='{asset_class}'. "
                "Try broader filters."
            ),
        )

    return _ok(
        filters_applied={"status": status, "asset_class": asset_class},
        total_matched=stats["total_matched"],
        total_aum_millions=stats["total_aum_millions"],
        count_by_status=stats["count_by_status"],
        count_by_type=stats["count_by_type"],
        strategies=[s.model_dump(mode="json") for s in summaries],
    )


# ---------------------------------------------------------------------------
# Tool: get_strategy_metadata
# ---------------------------------------------------------------------------


@mcp.tool(
    description=(
        "Return the full specification for a single strategy, including: "
        "universe (tradeable instrument set), rebalance frequency, inception date "
        "(when first deployed with real capital), creation date, description, "
        "AUM, status, strategy type, and author. "
        "Use this after get_strategy when you need the complete picture."
    )
)
def get_strategy_metadata(strategy_id: str) -> str:
    """Retrieve full metadata for one strategy by its code ID.

    Parameters
    ----------
    strategy_id:
        The unique code identifier of the strategy (e.g. ``"FUT_RATES_TREND_001"``).

    Returns
    -------
    JSON object with all strategy fields:
      id, name, strategy_type, creation_date, inception_date (null if never
      deployed), aum_millions, status, author, universe, rebalance_frequency,
      description.

    On failure: JSON object with key ``"error"``.
    """
    if not strategy_id or not strategy_id.strip():
        return _error("strategy_id must be a non-empty string.")

    strategy = data_store.get_strategy(strategy_id.strip())

    if strategy is None:
        all_ids = sorted(s.id for s in data_store.get_all_strategies())
        return _error(
            f"Strategy '{strategy_id}' not found.",
            hint="Use list_strategies() to browse valid IDs.",
            available_ids=all_ids,
        )

    # Serialise the full model; Pydantic handles date → ISO string via mode="json".
    payload = strategy.model_dump(mode="json")

    # Annotate nullable inception_date so the consumer doesn't have to guess.
    if payload["inception_date"] is None:
        payload["inception_date_note"] = (
            "This strategy has not yet been deployed with real capital. "
            "inception_date will be set when the strategy goes live."
        )

    return json.dumps(payload, indent=2)


# ---------------------------------------------------------------------------
# Resource: strategies://catalogue
# ---------------------------------------------------------------------------


@mcp.resource("strategies://catalogue")
def strategies_catalogue_resource() -> str:
    """Resource: full catalogue snapshot — all 20 strategies as JSON array."""
    strategies = data_store.get_all_strategies()
    return json.dumps(
        [s.model_dump(mode="json") for s in strategies],
        indent=2,
        default=str,
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    mcp.run()

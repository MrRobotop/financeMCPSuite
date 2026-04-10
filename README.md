# Finance MCP Suite

A collection of three [Model Context Protocol](https://modelcontextprotocol.io/) servers that expose financial strategy data -- metadata, P&L history, and risk attribution -- to any MCP-compatible client (Claude Desktop, Claude Code, custom agents, or the bundled CLI).

All servers share a single SQLite database seeded with **20 realistic mock strategies** across equity, futures, and FX asset classes, each with **3+ years of synthetic daily P&L data** (850+ trading days).  No external data source required.

---

## Getting Started

### Prerequisites

- **Python 3.11+**
- **pip** (or any PEP 517-compatible installer)

### 1. Clone and install

```bash
git clone https://github.com/<your-username>/financeMCPSuite.git
cd financeMCPSuite
pip install -e ".[dev]"
```

This installs the package in editable mode with all dependencies (`mcp`, `pydantic`, `click`, `numpy`, `pandas`, `rich`) and dev tools (`pytest`, `pytest-asyncio`).

### 2. Verify the install

```bash
finance-mcp --help
```

You should see:

```
Usage: finance-mcp [OPTIONS] COMMAND [ARGS]...

  Finance MCP Suite — query investment strategy data from the CLI.

Options:
  --json      Output raw JSON instead of formatted tables.
  -h, --help  Show this message and exit.

Commands:
  get-metrics      Compute full risk-adjusted performance metrics for a strategy.
  get-pnl          Show daily P&L for a strategy over a date range.
  get-risk         Show factor risk attribution for a strategy.
  get-strategy     Show full specification for a single strategy.
  list-strategies  List all investment strategies with optional filtering.
```

### 3. Run the tests

```bash
pytest tests/ -v
```

All 133 tests should pass (data-store, metric formulas, and MCP tool integration).

### 4. Try the CLI

```bash
# List all live equity strategies
finance-mcp list-strategies --status live --asset-class equity

# Full detail on a strategy
finance-mcp get-strategy FUT_RATES_TREND_001

# Recent P&L (last 30 trading days by default)
finance-mcp get-pnl EQLS_US_MOM_001

# P&L for a specific date range
finance-mcp get-pnl FX_CARRY_G10_001 --start 2025-01-01 --end 2025-06-30

# Full performance metrics (Sharpe, Sortino, Calmar, drawdown, etc.)
finance-mcp get-metrics FUT_RATES_TREND_001

# Performance metrics with a 4% risk-free rate
finance-mcp get-metrics EQLS_US_MOM_001 --rf 0.04

# Risk attribution (factor decomposition)
finance-mcp get-risk EQLS_US_MOM_001 --period 90d

# Raw JSON output (pipe to jq, save to file, etc.)
finance-mcp --json get-metrics FX_CARRY_G10_001 | jq '.sharpe_ratio'
```

---

## Project Layout

```
financeMCPSuite/
├── mcp_servers/
│   ├── strategy_metadata/server.py   # Strategy info (names, AUM, status, authors)
│   ├── pnl_history/server.py         # Daily P&L, cumulative returns, risk metrics
│   └── risk_attribution/server.py    # Factor-based risk decomposition
├── shared/
│   ├── models.py                     # Pydantic models + metric calculations
│   └── data_store.py                 # SQLite data layer (20 strategies, 3yr PnL)
├── cli/
│   └── query.py                      # Click CLI with rich-formatted output
├── tests/
│   ├── test_metadata.py              # Strategy metadata tests
│   └── test_pnl.py                   # PnL + metric formula tests (90 tests)
├── pyproject.toml
├── IMPROVEMENTS.md                   # Improvement roadmap
└── README.md
```

---

## MCP Servers

Each server runs over **stdio** transport and is compatible with any MCP client.

### Strategy Metadata (`strategy-metadata`)

Manages information about 20 investment strategies.

| Tool | Description |
|------|-------------|
| `get_strategy(strategy_id)` | Concise summary: name, type, AUM, status, author |
| `list_strategies(status, asset_class)` | Filtered catalogue with aggregate stats |
| `get_strategy_metadata(strategy_id)` | Full spec: universe, rebalance frequency, description |

Resource: `strategies://catalogue` -- full JSON snapshot of all strategies.

**Strategy IDs** follow a naming convention: `{ASSET}_{REGION}_{SIGNAL}_{VERSION}`.
Examples: `EQLS_US_MOM_001`, `FUT_RATES_TREND_001`, `FX_CARRY_G10_001`.

### PnL History (`pnl-history`)

Daily profit-and-loss time series with full performance analytics.

| Tool | Description |
|------|-------------|
| `get_daily_pnl(strategy_id, start_date?, end_date?)` | Daily P&L series with NAV |
| `get_cumulative_pnl(strategy_id, start_date?, end_date?)` | Cumulative return series (rebased to 0) |
| `get_performance_metrics(strategy_id, start_date?, end_date?, risk_free_rate?)` | Sharpe, Sortino, Calmar, max drawdown, win rate, skewness, kurtosis |
| `get_latest_pnl(strategy_id)` | Most recent single-day snapshot |
| `get_top_performers(n?, lookback_days?)` | Cross-strategy ranking by recent PnL |

All metric calculations are implemented from scratch using NumPy/pandas -- no external finance library.

### Risk Attribution (`risk-attribution`)

Factor-based risk decomposition across five systematic factors.

| Tool | Description |
|------|-------------|
| `get_risk_attribution(strategy_id, snapshot_date?)` | Factor contributions + total volatility |
| `get_factor_exposure(factor_name)` | All strategies ranked by exposure to one factor |
| `compare_risk(strategy_id_a, strategy_id_b)` | Side-by-side risk comparison |
| `list_risk_factors()` | Available factor names |

Factors: `market_beta`, `sector_rotation`, `rates_duration`, `fx_exposure`, `credit_spread`.

Resource: `risk://factors` -- list of available factors.

---

## Connect to Claude Desktop

Add the servers to `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS) or `%APPDATA%\Claude\claude_desktop_config.json` (Windows):

```json
{
  "mcpServers": {
    "strategy-metadata": {
      "command": "python",
      "args": ["-m", "mcp_servers.strategy_metadata.server"],
      "cwd": "/absolute/path/to/financeMCPSuite"
    },
    "pnl-history": {
      "command": "python",
      "args": ["-m", "mcp_servers.pnl_history.server"],
      "cwd": "/absolute/path/to/financeMCPSuite"
    },
    "risk-attribution": {
      "command": "python",
      "args": ["-m", "mcp_servers.risk_attribution.server"],
      "cwd": "/absolute/path/to/financeMCPSuite"
    }
  }
}
```

> **Tip:** Replace `"python"` with the absolute path to the Python binary where
> you installed the package (e.g. `/path/to/financeMCPSuite/.venv/bin/python`).

Restart Claude Desktop.  The tools will appear automatically.  You can then ask Claude things like:

- *"List all live equity strategies"*
- *"Show me the Sharpe ratio and max drawdown for FUT_RATES_TREND_001"*
- *"Compare the risk profiles of EQLS_US_MOM_001 and FX_CARRY_G10_001"*

---

## Connect to Claude Code

In your terminal, register the servers:

```bash
claude mcp add strategy-metadata -- python -m mcp_servers.strategy_metadata.server
claude mcp add pnl-history -- python -m mcp_servers.pnl_history.server
claude mcp add risk-attribution -- python -m mcp_servers.risk_attribution.server
```

The tools are now available inside Claude Code sessions.

---

## Synthetic Data

The SQLite database is auto-generated on first run and contains:

- **20 strategies** across equity (7), futures (7), and FX (6) with a mix of live (11), paper (5), and retired (4) statuses
- **850+ trading days** of daily PnL per strategy (Jan 2023 -- Apr 2026)
- **Realistic return properties**: Sharpe ratios from 0.3 to 2.1, different volatility levels, fat-tail shocks (negative skew for equity/carry, positive for trend-following), and AR(1) momentum
- **24 months** of monthly risk attribution snapshots per strategy

The data is fully reproducible (seeded RNG).  Delete `finance_data.db` to regenerate.

---

## Performance Metrics

The `get_performance_metrics` tool and `compute_metrics()` function calculate:

| Metric | Formula |
|--------|---------|
| Total Return | `product(1 + r_i) - 1` |
| Annualised Return (CAGR) | `growth^(252/n) - 1` |
| Annualised Volatility | `std(r, ddof=1) * sqrt(252)` |
| Sharpe Ratio | `mean(excess_r) * sqrt(252) / std(excess_r, ddof=1)` |
| Sortino Ratio | `(R_annual - R_f) / downside_vol` |
| Calmar Ratio | `R_annual / abs(max_drawdown)` |
| Max Drawdown | `min((equity - running_peak) / running_peak)` |
| Win Rate | `count(r > 0) / n` |
| Profit Factor | `sum(positive_r) / abs(sum(negative_r))` |
| Skewness | Fisher bias-corrected (Joanes & Gill 1998) |
| Excess Kurtosis | Fisher bias-corrected, 0 = Normal |

All formulas are implemented in `shared/models.py` with inline documentation.

---

## CLI Reference

```
finance-mcp [--json] <command> [options]
```

| Command | Description | Key Options |
|---------|-------------|-------------|
| `list-strategies` | Browse all strategies | `--status`, `--asset-class` |
| `get-strategy <id>` | Full strategy specification | |
| `get-pnl <id>` | Daily P&L table | `--start`, `--end`, `--rows` |
| `get-metrics <id>` | Risk-adjusted performance | `--start`, `--end`, `--rf` |
| `get-risk <id>` | Factor risk attribution | `--period 30d\|90d\|1y` |

Global flags:
- `--json` -- output raw JSON (also settable via `FINANCE_MCP_JSON=1`)
- `-h` / `--help` -- help text on any command

---

## Tech Stack

- **Python 3.11+**
- **[MCP SDK](https://github.com/modelcontextprotocol/python-sdk)** -- Model Context Protocol server framework
- **Pydantic v2** -- data validation and serialisation
- **NumPy** -- synthetic return generation
- **pandas** -- metric calculations
- **Click** -- CLI framework
- **Rich** -- terminal formatting (coloured tables, panels, spark bars)
- **SQLite** -- zero-config embedded database
- **pytest** -- test framework

---

## License

MIT

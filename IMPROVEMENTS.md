# Finance MCP Suite -- Improvement Plan

This document catalogues concrete improvements across code quality, testing,
developer experience, and feature depth.  Each section is self-contained and
can be tackled independently.

---

## 1. Testing gaps

### 1.1 Risk attribution server has zero tests

`tests/test_risk.py` does not exist.  We need:

- **Data-store layer**: verify `get_risk_attribution()`, `get_factor_exposure()`,
  `compare_risk()` return well-formed models; verify 24 monthly snapshots exist
  for each strategy; verify factor contributions sum to roughly total_risk minus
  residual.
- **Server tool layer**: call each of the four tools directly (`get_risk_attribution`,
  `get_factor_exposure`, `compare_risk`, `list_risk_factors`); assert JSON shape;
  test error paths (unknown strategy, unknown factor, missing snapshot date).
- Follow the same pattern as `test_metadata.py` / `test_pnl.py`: a `fresh_db`
  fixture that monkeypatches `DB_PATH` to `tmp_path`, and a `tools` fixture
  that lazily imports the server module.

### 1.2 CLI has zero tests

`tests/test_cli.py` does not exist.  We need:

- Use Click's `CliRunner` to invoke commands in-process.
- Test `--json` output is valid JSON for each command.
- Test `--help` on every command exits 0.
- Test error messages for invalid strategy IDs, bad dates, etc.
- Test filter combinations: `--status live --asset-class equity`.
- Mock `_call_mcp` (or the underlying `stdio_client`) to avoid spawning real
  subprocesses in tests -- inject canned JSON responses.

### 1.3 Edge-case metric tests

- `compute_metrics` with exactly 2 records (the minimum).
- A strategy with zero losing days (profit_factor = inf).
- A strategy with zero winning days.
- All-flat returns (zero vol) -- Sharpe should be 0, not NaN/crash.

---

## 2. Code quality & robustness

### 2.1 Suppress MCP INFO logs leaking to terminal

When running `finance-mcp get-strategy ...`, the MCP library prints INFO lines
to stderr:

```
INFO     Processing request of type CallToolRequest   server.py:727
```

The CLI should configure logging to suppress these, e.g.:

```python
import logging
logging.getLogger("mcp").setLevel(logging.WARNING)
```

Or redirect the server subprocess stderr to `DEVNULL`.

### 2.2 Tighten `sys.path` manipulation

Every server does `sys.path.insert(0, ...)` at import time.  This is fragile and
can shadow packages.  Better alternatives:

- Rely on `pip install -e .` making all packages importable.
- Remove the `sys.path.insert` lines from server modules.
- Add a guard: `if __name__ == "__main__":` for the path insertion if it must stay.

### 2.3 Add `py.typed` marker

Add an empty `shared/py.typed` file so downstream tools (mypy, pyright) recognise
the package as typed.  Add `mypy` or `pyright` to `[project.optional-dependencies.dev]`
and verify the codebase passes strict type-checking.

### 2.4 Pin minimum Python version

`pyproject.toml` says `requires-python = ">=3.11"` but the union-type syntax
(`str | None`) in server files needs 3.10+.  Since we also use `from __future__
import annotations` everywhere, we're actually fine on 3.10, but the import of
`mcp` may require 3.11.  Verify and document.

### 2.5 Add a `conftest.py`

Move the shared `fresh_db` fixture into `tests/conftest.py` so it isn't
duplicated across test files.  This also ensures future test modules get the
temp-DB redirect automatically.

---

## 3. Developer experience

### 3.1 Add a Makefile (or justfile)

Common tasks should be one command:

```makefile
.PHONY: install test lint fmt serve-strategy serve-pnl serve-risk

install:
	pip install -e ".[dev]"

test:
	python -m pytest tests/ -v

lint:
	ruff check .

fmt:
	ruff format .

serve-strategy:
	python -m mcp_servers.strategy_metadata.server

serve-pnl:
	python -m mcp_servers.pnl_history.server

serve-risk:
	python -m mcp_servers.risk_attribution.server
```

### 3.2 Add GitHub Actions CI

`.github/workflows/ci.yml` should:

1. Matrix test on Python 3.11 and 3.12.
2. Install with `pip install -e ".[dev]"`.
3. Run `ruff check .` and `ruff format --check .`.
4. Run `pytest tests/ -v`.

### 3.3 Add a `CONTRIBUTING.md`

Brief guide: how to add a new strategy, how to add a new MCP tool, how the
schema versioning works, and the test conventions.

### 3.4 Pre-commit hooks

Add a `.pre-commit-config.yaml` with:

- `ruff` (lint + format)
- `check-yaml`, `end-of-file-fixer`, `trailing-whitespace`

---

## 4. Feature improvements

### 4.1 Add a `get_correlation_matrix` tool to PnL server

Compute pairwise return correlations across strategies over a date range.
Useful for portfolio construction.  Return as a dict of dicts or a flattened
list of `{strategy_a, strategy_b, correlation}` records.

### 4.2 Add a `get_drawdown_periods` tool

Return a list of drawdown episodes for a strategy: start date, trough date,
recovery date, depth (%), and duration.  Helpful for understanding when and
how often a strategy underperforms.

### 4.3 Stress-test / scenario tool

Given a date range that represents a historical stress event (e.g. "2025-03-01
to 2025-03-15"), return all strategies' cumulative returns during that window,
sorted worst-to-best.  Lets the user ask "how did the book do during the March
selloff?"

### 4.4 Portfolio-level aggregation

Add a tool that accepts a list of `{strategy_id, weight}` pairs and returns
the blended portfolio's daily PnL, cumulative return, and performance metrics.
Requires no new data -- just weighted-sum existing series.

### 4.5 Export to CSV / Parquet

Add a `--export csv` or `--export parquet` flag to `get-pnl` CLI command for
downstream use in Excel / pandas / R.

### 4.6 Interactive TUI mode

Use `textual` to build a dashboard that auto-refreshes: live strategy table,
PnL sparklines, and a metrics panel.  This is a stretch goal.

---

## 5. Data improvements

### 5.1 Add benchmark returns

Seed returns for SPX, SXXP, EM, and G10 FX indices.  Allow performance_metrics
to compute excess return and information ratio relative to a benchmark.

### 5.2 Configurable date range

Currently `PNL_START_DATE` and `PNL_END_DATE` are hardcoded in `data_store.py`.
Make them configurable via environment variables or a `config.toml` so users can
generate longer or shorter histories.

### 5.3 Sector / country attribution for equity strategies

Extend the risk model to include sector-level attribution (technology, healthcare,
etc.) for equity strategies.  The factor model is already structured to support
this -- add more factors to `AVAILABLE_FACTORS` and the seeding logic.

---

## 6. Documentation

### 6.1 Rewrite README.md

The current README is outdated -- it references old CLI commands (`finance-query
strategy list`) and old strategy IDs (`STR-001`).  Rewrite it to match the
actual implementation:

- Accurate project layout
- Correct CLI commands (`finance-mcp list-strategies`, not `finance-query strategy list`)
- Correct strategy IDs (e.g. `EQLS_US_MOM_001`, not `STR-001`)
- "Getting Started" section with copy-pasteable commands
- Sample output screenshots or code blocks
- Claude Desktop / Claude Code integration instructions
- Links to MCP documentation

### 6.2 Add docstrings to `data_store.py` query functions

Functions like `get_pnl()`, `get_top_performers()`, `get_risk_attribution()` lack
parameter docstrings.  Adding them makes IDE tooltips more useful.

### 6.3 Add architecture diagram

A simple ASCII or Mermaid diagram showing:
```
Claude / LLM  <--stdio-->  MCP Server  <-->  SQLite
                                              (shared)
CLI (Click)   <--stdio-->  MCP Server  <-->  SQLite
```

---

## Priority order (recommended)

| Priority | Item | Effort | Impact |
|----------|------|--------|--------|
| P0 | 6.1 Rewrite README.md | 30 min | Blocks publishing |
| P0 | 2.1 Suppress MCP INFO logs | 10 min | CLI looks broken without it |
| P1 | 1.1 Risk attribution tests | 1 hr | Major test gap |
| P1 | 1.2 CLI tests | 1 hr | Major test gap |
| P1 | 3.2 GitHub Actions CI | 20 min | Enables confident merging |
| P1 | 2.5 Shared conftest.py | 15 min | Reduces duplication |
| P2 | 2.2 Remove sys.path hacks | 15 min | Cleaner imports |
| P2 | 3.1 Makefile | 10 min | DX improvement |
| P2 | 1.3 Edge-case metric tests | 30 min | Hardens the core |
| P3 | 4.1-4.6 New features | varies | Nice-to-have |
| P3 | 5.1-5.3 Data improvements | varies | Nice-to-have |

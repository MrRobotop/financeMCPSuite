"""Finance MCP Suite — CLI (finance-mcp).

Queries the three MCP servers over stdio and renders results as rich tables.
Pass --json anywhere before the sub-command to switch to raw JSON output.

Commands
--------
  finance-mcp list-strategies  [--status live|paper|retired] [--asset-class equity|futures|fx]
  finance-mcp get-strategy     <strategy_id>
  finance-mcp get-pnl          <strategy_id> [--start YYYY-MM-DD] [--end YYYY-MM-DD] [--rows N]
  finance-mcp get-metrics      <strategy_id> [--start YYYY-MM-DD] [--end YYYY-MM-DD]
  finance-mcp get-risk         <strategy_id> [--period 30d|90d|1y]

Global flag
-----------
  --json   Output raw JSON instead of formatted tables (useful for piping / scripting).

Examples
--------
  finance-mcp list-strategies --status live --asset-class equity
  finance-mcp --json get-strategy EQLS_US_MOM_001
  finance-mcp get-pnl FUT_RATES_TREND_001 --start 2025-01-01 --end 2025-12-31
  finance-mcp get-metrics FX_CARRY_G10_001
  finance-mcp get-risk EQLS_US_MOM_001 --period 90d
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

# Suppress verbose INFO logs emitted by the MCP library's internal HTTP/stdio
# machinery -- they are noise in a CLI context.
logging.getLogger("mcp").setLevel(logging.WARNING)

import click
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from rich.columns import Columns
from rich.console import Console
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

# ── module-level console (stderr=True keeps the spinner off stdout) ───────────

console = Console(highlight=False)
err_console = Console(stderr=True, style="bold red")

# ── MCP server module names ───────────────────────────────────────────────────

_MOD_STRATEGY = "mcp_servers.strategy_metadata.server"
_MOD_PNL      = "mcp_servers.pnl_history.server"
_MOD_RISK     = "mcp_servers.risk_attribution.server"

# Risk snapshot dates match the seed formula: date(2026,4,1) - timedelta(days=30*m)
_RISK_SNAPSHOTS: dict[str, str] = {
    "30d": (date(2026, 4, 1) - timedelta(days=30)).isoformat(),   # 2026-03-02
    "90d": (date(2026, 4, 1) - timedelta(days=90)).isoformat(),   # 2026-01-01
    "1y":  (date(2026, 4, 1) - timedelta(days=360)).isoformat(),  # 2025-04-06
}

# ── MCP client helpers ────────────────────────────────────────────────────────


async def _call_mcp(module: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Connect to an MCP server subprocess and call one tool.

    Returns the parsed JSON response dict.  On any transport or protocol error
    the dict will contain an ``"error"`` key with a human-readable message.
    """
    params = StdioServerParameters(command=sys.executable, args=["-m", module], env=None)
    try:
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(tool, arguments)
                parts = result.content
                if not parts:
                    return {"error": "Server returned no content."}
                raw = "\n".join(
                    p.text if hasattr(p, "text") else str(p) for p in parts
                )
                return json.loads(raw)
    except asyncio.TimeoutError:
        return {"error": f"Connection to '{module}' timed out after 30 s."}
    except json.JSONDecodeError as exc:
        return {"error": f"Server returned non-JSON output: {exc}"}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"Could not reach server '{module}': {exc}"}


def _fetch(module: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Run the async MCP call under a rich spinner and return the parsed result."""
    with console.status("[dim]Querying MCP server…[/dim]", spinner="dots"):
        return asyncio.run(_call_mcp(module, tool, arguments))


def _die(message: str) -> None:
    """Print an error and exit with code 1."""
    err_console.print(f"✗  {message}")
    sys.exit(1)


def _check(data: dict[str, Any]) -> None:
    """Exit with a friendly message if the server returned an error payload."""
    if "error" in data:
        _die(str(data["error"]))


# ── Colour / formatting helpers ───────────────────────────────────────────────


def _signed(value: float, fmt: str = "+.2f", unit: str = "") -> Text:
    """Return a green/red rich Text for a signed numeric value."""
    t = Text(f"{value:{fmt}}{unit}")
    t.stylize("green" if value >= 0 else "red")
    return t


def _pct(value: float) -> Text:
    return _signed(value, fmt="+.3f", unit="%")


def _pnl(value: float) -> Text:
    return _signed(value, fmt="+.4f")


def _metric_value(value: float, fmt: str = ".4f", good_positive: bool = True) -> Text:
    """Colour a metric value: green if 'good', red if 'bad', white if neutral."""
    t = Text(f"{value:{fmt}}")
    if good_positive:
        t.stylize("green" if value > 0 else ("red" if value < 0 else ""))
    else:
        # For drawdown / loss metrics the sign convention is inverted
        t.stylize("red" if value > 0 else ("green" if value < 0 else ""))
    return t


def _status_badge(status: str) -> Text:
    style = {"live": "bold bright_green", "paper": "yellow", "retired": "dim"}.get(status, "")
    return Text(status.upper(), style=style)


def _type_badge(stype: str) -> Text:
    style = {"equity": "cyan", "futures": "magenta", "fx": "blue"}.get(stype, "")
    return Text(stype, style=style)


def _spark(value: float, max_val: float, width: int = 22) -> str:
    """ASCII spark-bar using block characters (empty = ░, full = █)."""
    if max_val <= 0 or value <= 0:
        return "░" * width
    filled = round(min(value / max_val, 1.0) * width)
    return "█" * filled + "░" * (width - filled)


def _sharpe_bar(sharpe: float, max_sharpe: float = 2.5, width: int = 16) -> str:
    return _spark(max(sharpe, 0), max_sharpe, width)


# ── Render: list-strategies ───────────────────────────────────────────────────


def _render_strategy_list(data: dict[str, Any]) -> None:
    """Render the list-strategies response as a rich table."""
    strategies = data.get("strategies", [])
    if not strategies:
        console.print("[yellow]No strategies matched the given filters.[/yellow]")
        return

    table = Table(
        show_header=True,
        header_style="bold bright_white on grey23",
        border_style="grey50",
        show_lines=False,
        row_styles=["", "on grey7"],
    )
    table.add_column("ID", style="bold", no_wrap=True, min_width=20)
    table.add_column("Name", min_width=30)
    table.add_column("Type", justify="center", no_wrap=True)
    table.add_column("Status", justify="center", no_wrap=True)
    table.add_column("AUM ($mm)", justify="right", no_wrap=True)
    table.add_column("Author", no_wrap=True)
    table.add_column("Created", justify="center", no_wrap=True)

    for s in strategies:
        status   = s.get("status", "")
        row_style = "bold" if status == "live" else ("dim" if status == "retired" else "")

        aum = s.get("aum_millions", 0)
        aum_text = Text(f"{aum:,.1f}" if aum > 0 else "—", style=row_style)

        table.add_row(
            Text(s.get("id", ""), style=row_style),
            Text(s.get("name", ""), style=row_style),
            _type_badge(s.get("strategy_type", "")),
            _status_badge(status),
            aum_text,
            Text(s.get("author", ""), style=row_style),
            Text(s.get("creation_date", ""), style="dim"),
        )

    # Summary footer
    filters   = data.get("filters_applied", {})
    total     = data.get("total_matched", len(strategies))
    total_aum = data.get("total_aum_millions", 0.0)
    by_status = data.get("count_by_status", {})
    by_type   = data.get("count_by_type", {})

    status_line = (
        f"[bold bright_green]{by_status.get('live',0)} live[/]"
        f"  [yellow]{by_status.get('paper',0)} paper[/]"
        f"  [dim]{by_status.get('retired',0)} retired[/]"
    )
    type_line = (
        f"[cyan]{by_type.get('equity',0)} equity[/]"
        f"  [magenta]{by_type.get('futures',0)} futures[/]"
        f"  [blue]{by_type.get('fx',0)} fx[/]"
    )

    f_status     = filters.get("status", "all")
    f_asset      = filters.get("asset_class", "all")
    filter_label = f"status=[bold]{f_status}[/]  asset-class=[bold]{f_asset}[/]"

    console.print()
    console.print(table)
    console.print(
        f"  {total} strategies  ·  {status_line}\n"
        f"  {type_line}  ·  Total AUM: [bold]${total_aum:,.1f}M[/]\n"
        f"  Filters: {filter_label}",
    )
    console.print()


# ── Render: get-strategy ──────────────────────────────────────────────────────


def _render_strategy_detail(data: dict[str, Any]) -> None:
    """Render full strategy metadata as a two-panel layout."""
    status = data.get("status", "")
    stype  = data.get("strategy_type", "")

    # ── Left panel: core fields ───────────────────────────────────────────────
    core = Table.grid(padding=(0, 2))
    core.add_column(style="dim")
    core.add_column()

    def _row(label: str, value: Any, value_style: str = "") -> None:
        core.add_row(label, Text(str(value), style=value_style))

    _row("ID",           data.get("id", ""),            "bold")
    _row("Type",         stype,                          {"equity": "cyan", "futures": "magenta", "fx": "blue"}.get(stype, ""))
    _row("Status",       status.upper(),                 {"live": "bold bright_green", "paper": "yellow", "retired": "dim"}.get(status, ""))
    _row("AUM",          f"${data.get('aum_millions', 0):,.1f}M")
    _row("Author",       data.get("author", ""),         "italic")
    _row("Rebalance",    data.get("rebalance_frequency", ""))
    _row("Created",      data.get("creation_date", ""),  "dim")

    inception = data.get("inception_date")
    if inception:
        _row("Inception", inception, "dim")
    else:
        _row("Inception", "not yet deployed", "dim italic")

    left_panel = Panel(core, title="[bold]Core Details[/]", border_style="grey50", padding=(1, 2))

    # ── Right panel: universe + description ───────────────────────────────────
    note = data.get("inception_date_note", "")
    desc_content = Table.grid(padding=(0, 1))
    desc_content.add_column(style="dim", no_wrap=True)
    desc_content.add_column()
    desc_content.add_row("Universe",    data.get("universe", ""))
    desc_content.add_row("Description", data.get("description", ""))
    if note:
        desc_content.add_row("Note",    Text(note, style="yellow italic"))

    right_panel = Panel(
        desc_content,
        title="[bold]Full Specification[/]",
        border_style="grey50",
        padding=(1, 2),
    )

    name = data.get("name", data.get("id", "Strategy"))
    console.print()
    console.print(Rule(f"[bold]{name}[/]", style="grey50"))
    console.print(Columns([left_panel, right_panel], equal=False, expand=True))
    console.print()


# ── Render: get-pnl ──────────────────────────────────────────────────────────


def _render_pnl(data: dict[str, Any], max_rows: int) -> None:
    """Render a daily PnL table (last ``max_rows`` records; 0 = all)."""
    records = data.get("records", [])
    if not records:
        console.print("[yellow]No records in the requested range.[/yellow]")
        return

    total_shown = len(records)
    if max_rows > 0 and len(records) > max_rows:
        records = records[-max_rows:]

    table = Table(
        show_header=True,
        header_style="bold bright_white on grey23",
        border_style="grey50",
        show_lines=False,
        row_styles=["", "on grey7"],
    )
    table.add_column("Date",          no_wrap=True,  justify="center")
    table.add_column("Return",        no_wrap=True,  justify="right")
    table.add_column("Daily P&L",     no_wrap=True,  justify="right")
    table.add_column("Cumulative P&L",no_wrap=True,  justify="right")
    table.add_column("NAV ($mm)",     no_wrap=True,  justify="right")

    for r in records:
        ret     = r.get("return_pct", 0.0)
        dpnl    = r.get("daily_pnl", 0.0)
        cumpnl  = r.get("cumulative_pnl", 0.0)
        nav     = r.get("nav", 0.0)
        table.add_row(
            r.get("date", ""),
            _pct(ret),
            _pnl(dpnl),
            _pnl(cumpnl),
            Text(f"{nav:,.2f}"),
        )

    # Summary header
    sid        = data.get("strategy_id", "")
    start      = data.get("start_date", "")
    end        = data.get("end_date", "")
    days       = data.get("trading_days", total_shown)
    total_pnl  = data.get("total_pnl_usd_mm", 0.0)

    omitted = total_shown - len(records)
    rows_label = (
        f"showing last {len(records)} of {total_shown} trading days"
        if omitted > 0
        else f"{total_shown} trading days"
    )

    console.print()
    console.print(
        f"  [bold]{sid}[/]  ·  {start} → {end}  ·  {rows_label}\n"
        f"  Total P&L: {_pnl(total_pnl)}  ($mm from series start)"
    )
    console.print(table)
    console.print()


# ── Render: get-metrics ───────────────────────────────────────────────────────


def _render_metrics(data: dict[str, Any]) -> None:
    """Render performance metrics as grouped, colour-coded rows."""
    sid   = data.get("strategy_id", "")
    start = data.get("start_date", "")
    end   = data.get("end_date", "")
    n     = data.get("trading_days", 0)

    # Helper: add a row with optional bar indicator
    def _make_table() -> Table:
        t = Table.grid(padding=(0, 3))
        t.add_column(style="dim", min_width=26)
        t.add_column(min_width=12, justify="right")
        t.add_column(min_width=20)  # bar / annotation
        return t

    sharpe   = data.get("sharpe_ratio", 0.0)
    sortino  = data.get("sortino_ratio", 0.0)
    calmar   = data.get("calmar_ratio", 0.0)
    ann_ret  = data.get("annualised_return_pct", 0.0)
    ann_vol  = data.get("annualised_volatility_pct", 0.0)
    tot_ret  = data.get("total_return_pct", 0.0)
    max_dd   = data.get("max_drawdown_pct", 0.0)
    dd_dur   = data.get("max_drawdown_duration_days", 0)
    cur_dd   = data.get("current_drawdown_pct", 0.0)
    win_rate = data.get("win_rate_pct", 0.0)
    avg_win  = data.get("avg_win_pct", 0.0)
    avg_loss = data.get("avg_loss_pct", 0.0)
    pf       = data.get("profit_factor", 0.0)
    skew     = data.get("skewness", 0.0)
    kurt     = data.get("excess_kurtosis", 0.0)

    # ── Returns & Risk ────────────────────────────────────────────────────────
    ret_risk = _make_table()
    ret_risk.add_row("Total Return",         _pct(tot_ret),   "")
    ret_risk.add_row("Annualised Return",     _pct(ann_ret),   "")
    ret_risk.add_row("Annualised Volatility", Text(f"{ann_vol:.3f}%"), "")
    ret_risk.add_row(
        "Sharpe Ratio",
        _metric_value(sharpe),
        Text(_sharpe_bar(sharpe) + f"  {_sharpe_label(sharpe)}", style="dim"),
    )
    ret_risk.add_row(
        "Sortino Ratio",
        _metric_value(sortino),
        Text(_sharpe_bar(sortino) + f"  {_sharpe_label(sortino)}", style="dim"),
    )
    ret_risk.add_row(
        "Calmar Ratio",
        _metric_value(calmar),
        "",
    )

    # ── Drawdown ──────────────────────────────────────────────────────────────
    dd_table = _make_table()
    dd_pct_text = Text(f"{max_dd:+.3f}%", style="red" if max_dd < -5 else ("yellow" if max_dd < 0 else "green"))
    cur_dd_text  = Text(f"{cur_dd:+.3f}%", style="red" if cur_dd < -3 else ("yellow" if cur_dd < 0 else "green"))
    dd_table.add_row("Max Drawdown",          dd_pct_text, "")
    dd_table.add_row("Max DD Duration",       Text(f"{dd_dur} trading days"), "")
    dd_table.add_row("Current Drawdown",      cur_dd_text, "")

    # ── Distribution ─────────────────────────────────────────────────────────
    dist = _make_table()
    wr_text = Text(f"{win_rate:.1f}%", style="green" if win_rate > 52 else ("yellow" if win_rate > 48 else "red"))
    pf_text = Text(
        f"{pf:.3f}" if pf != float("inf") else "∞",
        style="green" if (pf == float("inf") or pf > 1.2) else ("yellow" if pf > 1 else "red"),
    )
    dist.add_row("Win Rate",         wr_text,                       "")
    dist.add_row("Avg Win",          Text(f"{avg_win:+.4f}%",  style="green"), "")
    dist.add_row("Avg Loss",         Text(f"{avg_loss:+.4f}%", style="red"),   "")
    dist.add_row("Profit Factor",    pf_text,                       "")
    dist.add_row(
        "Skewness",
        _metric_value(skew, fmt=".4f"),
        Text("← left tail heavier" if skew < -0.1 else ("→ right tail heavier" if skew > 0.1 else "≈ symmetric"), style="dim italic"),
    )
    dist.add_row(
        "Excess Kurtosis",
        _metric_value(kurt, fmt=".4f", good_positive=False),
        Text("fat tails" if kurt > 1 else ("≈ normal" if abs(kurt) < 0.5 else "thin tails"), style="dim italic"),
    )

    # ── Layout ────────────────────────────────────────────────────────────────
    console.print()
    console.print(Rule(f"[bold]Performance Metrics — {sid}[/]", style="grey50"))
    console.print(f"  [dim]{start} → {end}  ·  {n:,} trading days[/]")
    console.print()

    left  = Panel(ret_risk, title="[bold]Returns & Risk[/]",  border_style="grey50", padding=(0, 2))
    mid   = Panel(dd_table, title="[bold]Drawdown[/]",        border_style="grey50", padding=(0, 2))
    right = Panel(dist,     title="[bold]Distribution[/]",    border_style="grey50", padding=(0, 2))

    console.print(Columns([left, mid, right], equal=True, expand=True))
    console.print()


def _sharpe_label(s: float) -> str:
    if s >= 2.0:   return "excellent"
    if s >= 1.5:   return "very good"
    if s >= 1.0:   return "good"
    if s >= 0.5:   return "acceptable"
    return "weak"


# ── Render: get-risk ──────────────────────────────────────────────────────────


def _render_risk(data: dict[str, Any]) -> None:
    """Render risk attribution as a factor-contribution table with spark bars."""
    sid         = data.get("strategy_id", "")
    snap_date   = data.get("date", "")
    total_risk  = data.get("total_risk", 0.0)
    factors     = data.get("factor_contributions", {})
    residual    = data.get("residual_risk", 0.0)

    all_contribs = list(factors.values()) + [residual]
    max_contrib  = max(all_contribs) if all_contribs else 1.0

    table = Table(
        show_header=True,
        header_style="bold bright_white on grey23",
        border_style="grey50",
        show_lines=False,
        row_styles=["", "on grey7"],
    )
    table.add_column("Factor",          no_wrap=True, min_width=20)
    table.add_column("Contribution",    no_wrap=True, justify="right")
    table.add_column("Share",           no_wrap=True, justify="right")
    table.add_column("",                no_wrap=True, min_width=26)   # spark bar

    sorted_factors = sorted(factors.items(), key=lambda kv: kv[1], reverse=True)

    for fname, contrib in sorted_factors:
        share = contrib / total_risk * 100 if total_risk else 0
        bar   = _spark(contrib, max_contrib)
        table.add_row(
            Text(fname, style="cyan"),
            Text(f"{contrib:.4f}%"),
            Text(f"{share:.1f}%", style="dim"),
            Text(bar, style="green"),
        )

    # Residual row
    res_share = residual / total_risk * 100 if total_risk else 0
    table.add_row(
        Text("residual (idiosyncratic)", style="dim italic"),
        Text(f"{residual:.4f}%", style="dim"),
        Text(f"{res_share:.1f}%", style="dim"),
        Text(_spark(residual, max_contrib), style="dim"),
    )

    console.print()
    console.print(Rule(f"[bold]Risk Attribution — {sid}[/]", style="grey50"))
    console.print(
        f"  Snapshot date: [bold]{snap_date}[/]  ·  "
        f"Total risk: [bold red]{total_risk:.2f}%[/] annualised volatility"
    )
    console.print()
    console.print(table)
    console.print(
        f"\n  Risk factors: market_beta, sector_rotation, rates_duration, "
        f"fx_exposure, credit_spread  ·  [dim]all values in % of NAV[/]"
    )
    console.print()


# ── CLI definition ────────────────────────────────────────────────────────────


CONTEXT_SETTINGS = {
    "help_option_names": ["-h", "--help"],
    "max_content_width": 100,
}


@click.group(
    context_settings=CONTEXT_SETTINGS,
    invoke_without_command=True,
)
@click.option(
    "--json", "output_json",
    is_flag=True,
    default=False,
    envvar="FINANCE_MCP_JSON",
    help="Output raw JSON instead of formatted tables. Also settable via FINANCE_MCP_JSON=1.",
)
@click.pass_context
def cli(ctx: click.Context, output_json: bool) -> None:
    """Finance MCP Suite — query investment strategy data from the CLI.

    Three MCP servers are available:
    \b
      strategy-metadata  — strategy names, types, AUM, authors
      pnl-history        — daily P&L, cumulative returns, risk metrics
      risk-attribution   — factor risk decomposition

    Use [bold]-h[/bold] on any sub-command for detailed help.
    """
    ctx.ensure_object(dict)
    ctx.obj["json"] = output_json
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


# ── Command: list-strategies ──────────────────────────────────────────────────


@cli.command("list-strategies")
@click.option(
    "--status",
    type=click.Choice(["live", "paper", "retired", "all"], case_sensitive=False),
    default="all",
    show_default=True,
    help="Filter by operational status.",
)
@click.option(
    "--asset-class",
    type=click.Choice(["equity", "futures", "fx", "all"], case_sensitive=False),
    default="all",
    show_default=True,
    help="Filter by asset class / strategy type.",
)
@click.pass_context
def cmd_list_strategies(
    ctx: click.Context,
    status: str,
    asset_class: str,
) -> None:
    """List all investment strategies with optional filtering.

    \b
    Examples:
      finance-mcp list-strategies
      finance-mcp list-strategies --status live
      finance-mcp list-strategies --status live --asset-class equity
      finance-mcp --json list-strategies --asset-class fx
    """
    data = _fetch(_MOD_STRATEGY, "list_strategies", {
        "status": status.lower(),
        "asset_class": asset_class.lower(),
    })
    _check(data)
    if ctx.obj.get("json"):
        click.echo(json.dumps(data, indent=2, default=str))
        return
    _render_strategy_list(data)


# ── Command: get-strategy ─────────────────────────────────────────────────────


@cli.command("get-strategy")
@click.argument("strategy_id")
@click.pass_context
def cmd_get_strategy(ctx: click.Context, strategy_id: str) -> None:
    """Show full specification for a single strategy.

    STRATEGY_ID is the code name, e.g. EQLS_US_MOM_001 or FX_CARRY_G10_001.
    Run 'finance-mcp list-strategies' to browse available IDs.

    \b
    Examples:
      finance-mcp get-strategy FUT_RATES_TREND_001
      finance-mcp --json get-strategy FX_CARRY_ASIA_003
    """
    data = _fetch(_MOD_STRATEGY, "get_strategy_metadata", {"strategy_id": strategy_id})
    _check(data)
    if ctx.obj.get("json"):
        click.echo(json.dumps(data, indent=2, default=str))
        return
    _render_strategy_detail(data)


# ── Command: get-pnl ─────────────────────────────────────────────────────────


@cli.command("get-pnl")
@click.argument("strategy_id")
@click.option(
    "--start", "start_date",
    default=None,
    metavar="YYYY-MM-DD",
    help="First date to include (ISO 8601).  Defaults to start of available history.",
)
@click.option(
    "--end", "end_date",
    default=None,
    metavar="YYYY-MM-DD",
    help="Last date to include (ISO 8601).  Defaults to latest available date.",
)
@click.option(
    "--rows",
    default=30,
    show_default=True,
    metavar="N",
    help="Maximum rows to display (0 = show all).",
)
@click.pass_context
def cmd_get_pnl(
    ctx: click.Context,
    strategy_id: str,
    start_date: str | None,
    end_date: str | None,
    rows: int,
) -> None:
    """Show daily P&L for a strategy over a date range.

    By default the last --rows (30) trading days are shown.
    Specify --start / --end to constrain the window.  Use --rows 0 to show all.

    \b
    Examples:
      finance-mcp get-pnl EQLS_US_MOM_001
      finance-mcp get-pnl FUT_RATES_TREND_001 --start 2025-01-01 --end 2025-12-31
      finance-mcp get-pnl FX_CARRY_G10_001 --rows 0          # show everything
      finance-mcp --json get-pnl EQLS_EM_MOM_001 --rows 5
    """
    args: dict[str, Any] = {"strategy_id": strategy_id}
    if start_date:
        args["start_date"] = start_date
    if end_date:
        args["end_date"] = end_date

    data = _fetch(_MOD_PNL, "get_daily_pnl", args)
    _check(data)

    if ctx.obj.get("json"):
        click.echo(json.dumps(data, indent=2, default=str))
        return
    _render_pnl(data, max_rows=rows)


# ── Command: get-metrics ──────────────────────────────────────────────────────


@cli.command("get-metrics")
@click.argument("strategy_id")
@click.option(
    "--start", "start_date",
    default=None,
    metavar="YYYY-MM-DD",
    help="Start of evaluation window (ISO 8601).",
)
@click.option(
    "--end", "end_date",
    default=None,
    metavar="YYYY-MM-DD",
    help="End of evaluation window (ISO 8601).",
)
@click.option(
    "--rf", "risk_free_rate",
    default=0.0,
    show_default=True,
    metavar="RATE",
    type=float,
    help="Annualised risk-free rate as a decimal, e.g. 0.05 for 5%.",
)
@click.pass_context
def cmd_get_metrics(
    ctx: click.Context,
    strategy_id: str,
    start_date: str | None,
    end_date: str | None,
    risk_free_rate: float,
) -> None:
    """Compute full risk-adjusted performance metrics for a strategy.

    Metrics include: Sharpe ratio, Sortino ratio, Calmar ratio, annualised
    return and volatility, max drawdown (% and duration), current drawdown,
    win rate, profit factor, distribution skewness, and excess kurtosis.

    All calculations are performed server-side using pandas/NumPy — no
    external finance library required.

    \b
    Examples:
      finance-mcp get-metrics FUT_RATES_TREND_001
      finance-mcp get-metrics EQLS_US_MOM_001 --start 2025-01-01 --end 2025-12-31
      finance-mcp get-metrics FX_CARRY_G10_001 --rf 0.04
      finance-mcp --json get-metrics FX_VAL_G10_001
    """
    args: dict[str, Any] = {
        "strategy_id": strategy_id,
        "risk_free_rate": risk_free_rate,
    }
    if start_date:
        args["start_date"] = start_date
    if end_date:
        args["end_date"] = end_date

    data = _fetch(_MOD_PNL, "get_performance_metrics", args)
    _check(data)

    if ctx.obj.get("json"):
        click.echo(json.dumps(data, indent=2, default=str))
        return
    _render_metrics(data)


# ── Command: get-risk ─────────────────────────────────────────────────────────


@cli.command("get-risk")
@click.argument("strategy_id")
@click.option(
    "--period",
    type=click.Choice(["30d", "90d", "1y"], case_sensitive=False),
    default=None,
    help=(
        "Historical snapshot period.  "
        "30d ≈ one month ago, 90d ≈ three months ago, 1y ≈ one year ago.  "
        "Omit for the latest available snapshot."
    ),
)
@click.pass_context
def cmd_get_risk(
    ctx: click.Context,
    strategy_id: str,
    period: str | None,
) -> None:
    """Show factor risk attribution for a strategy.

    Risk is decomposed into five systematic factors (market_beta,
    sector_rotation, rates_duration, fx_exposure, credit_spread) plus a
    residual idiosyncratic component.  All values are in percent of NAV,
    annualised volatility.

    \b
    Examples:
      finance-mcp get-risk EQLS_US_MOM_001
      finance-mcp get-risk FUT_RATES_TREND_001 --period 90d
      finance-mcp get-risk FX_CARRY_G10_001 --period 1y
      finance-mcp --json get-risk EQLS_EM_MOM_001 --period 30d
    """
    args: dict[str, Any] = {"strategy_id": strategy_id}
    if period:
        snapshot = _RISK_SNAPSHOTS.get(period.lower())
        if snapshot:
            args["snapshot_date"] = snapshot

    data = _fetch(_MOD_RISK, "get_risk_attribution", args)
    _check(data)

    if ctx.obj.get("json"):
        click.echo(json.dumps(data, indent=2, default=str))
        return
    _render_risk(data)


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    cli()

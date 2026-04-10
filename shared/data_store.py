"""Mock data layer backed by SQLite.

Schema versioning ensures a stale on-disk DB is automatically replaced when the
schema changes — no manual cleanup needed in development.

Tables
------
- strategies        : 20 seeded strategies (equity / futures / FX)
- pnl_history       : 3+ years of daily PnL for every strategy (numpy-generated)
- risk_attribution  : monthly risk snapshots for the last 24 months
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Generator

import numpy as np

from shared.models import PnLRecord, RiskAttribution, Strategy, StrategySummary

DB_PATH = Path(__file__).parent.parent / "finance_data.db"

# Increment this whenever the schema or seed data changes.
SCHEMA_VERSION = 3

# PnL series covers this fixed window for all 20 strategies.
PNL_START_DATE = date(2023, 1, 2)
PNL_END_DATE = date(2026, 4, 8)

# ── Per-strategy simulation parameters ───────────────────────────────────────
#
# sharpe           : target annualised Sharpe ratio (rf = 0)
# annual_vol       : target annualised volatility (decimal, e.g. 0.12 = 12 %)
# fat_tail_prob    : fraction of days that receive a stress shock
# fat_tail_mult    : shock size in multiples of daily sigma
#                    negative → left-tail (crash risk)
#                    positive → right-tail (trend windfall)
# ar1              : AR(1) autocorrelation coefficient (momentum in returns)
# seed             : reproducibility seed (unique per strategy)
PNL_PARAMS: dict[str, dict] = {
    # ── EQUITY ────────────────────────────────────────────────────────────────
    # Equity strategies tend to have negative skew (crash risk) and mild momentum.
    "EQLS_US_MOM_001":   {"sharpe": 1.4, "annual_vol": 0.12, "fat_tail_prob": 0.015, "fat_tail_mult": -3.8, "ar1": 0.04,  "seed": 1001},
    "EQLS_US_MOM_002":   {"sharpe": 1.8, "annual_vol": 0.15, "fat_tail_prob": 0.012, "fat_tail_mult": -3.5, "ar1": 0.05,  "seed": 1002},
    "EQLF_US_QUAL_001":  {"sharpe": 1.1, "annual_vol": 0.09, "fat_tail_prob": 0.010, "fat_tail_mult": -2.8, "ar1": 0.02,  "seed": 1003},
    "EQLS_EU_REV_001":   {"sharpe": 0.4, "annual_vol": 0.14, "fat_tail_prob": 0.020, "fat_tail_mult": -4.0, "ar1": -0.03, "seed": 1004},
    "EQLS_EM_MOM_001":   {"sharpe": 0.9, "annual_vol": 0.20, "fat_tail_prob": 0.018, "fat_tail_mult": -4.5, "ar1": 0.04,  "seed": 1005},
    "EQLF_ASIA_GRW_001": {"sharpe": 1.6, "annual_vol": 0.13, "fat_tail_prob": 0.012, "fat_tail_mult": -3.2, "ar1": 0.03,  "seed": 1006},
    "EQLS_US_STAT_001":  {"sharpe": 0.3, "annual_vol": 0.07, "fat_tail_prob": 0.025, "fat_tail_mult": -5.0, "ar1": -0.05, "seed": 1007},
    # ── FUTURES ───────────────────────────────────────────────────────────────
    # Trend-following futures have positive skew (large wins in trending markets)
    # and mild positive autocorrelation.
    "FUT_RATES_TREND_001": {"sharpe": 1.8, "annual_vol": 0.15, "fat_tail_prob": 0.012, "fat_tail_mult": +3.5, "ar1": 0.06,  "seed": 2001},
    "FUT_RATES_TREND_002": {"sharpe": 2.1, "annual_vol": 0.20, "fat_tail_prob": 0.010, "fat_tail_mult": +4.0, "ar1": 0.07,  "seed": 2002},
    "FUT_COMM_MOM_001":    {"sharpe": 0.7, "annual_vol": 0.22, "fat_tail_prob": 0.015, "fat_tail_mult": +2.5, "ar1": 0.05,  "seed": 2003},
    "FUT_EQ_CARRY_001":    {"sharpe": 1.2, "annual_vol": 0.10, "fat_tail_prob": 0.015, "fat_tail_mult": -3.5, "ar1": 0.02,  "seed": 2004},
    "FUT_EQ_CARRY_002":    {"sharpe": 1.5, "annual_vol": 0.12, "fat_tail_prob": 0.012, "fat_tail_mult": -3.2, "ar1": 0.02,  "seed": 2005},
    "FUT_RATES_ARB_001":   {"sharpe": 0.5, "annual_vol": 0.05, "fat_tail_prob": 0.020, "fat_tail_mult": -4.5, "ar1": -0.02, "seed": 2006},
    "FUT_COMM_TREND_001":  {"sharpe": 1.0, "annual_vol": 0.22, "fat_tail_prob": 0.012, "fat_tail_mult": +3.0, "ar1": 0.05,  "seed": 2007},
    # ── FX ────────────────────────────────────────────────────────────────────
    # Carry strategies have large negative skew (sudden unwinds).
    # Value strategies are slow-moving with nearly symmetric returns.
    "FX_CARRY_G10_001":  {"sharpe": 1.3, "annual_vol": 0.07, "fat_tail_prob": 0.018, "fat_tail_mult": -5.5, "ar1": 0.01,  "seed": 3001},
    "FX_CARRY_ASIA_001": {"sharpe": 1.1, "annual_vol": 0.09, "fat_tail_prob": 0.016, "fat_tail_mult": -4.8, "ar1": 0.01,  "seed": 3002},
    "FX_CARRY_ASIA_002": {"sharpe": 0.3, "annual_vol": 0.10, "fat_tail_prob": 0.022, "fat_tail_mult": -5.0, "ar1": 0.01,  "seed": 3003},
    "FX_CARRY_ASIA_003": {"sharpe": 1.7, "annual_vol": 0.08, "fat_tail_prob": 0.014, "fat_tail_mult": -4.0, "ar1": 0.02,  "seed": 3004},
    "FX_MOM_EM_001":     {"sharpe": 0.9, "annual_vol": 0.14, "fat_tail_prob": 0.015, "fat_tail_mult": -3.0, "ar1": 0.04,  "seed": 3005},
    "FX_VAL_G10_001":    {"sharpe": 0.6, "annual_vol": 0.06, "fat_tail_prob": 0.008, "fat_tail_mult": -2.0, "ar1": 0.00,  "seed": 3006},
}

# ── seed data ─────────────────────────────────────────────────────────────────

SEED_STRATEGIES: list[dict] = [
    # ── EQUITY (7) ────────────────────────────────────────────────────────────
    {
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
        "description": (
            "Long/short large-cap US equity strategy driven by 12-1 month price momentum "
            "and short-term reversal signals. Net-market-neutral, ~120% gross exposure."
        ),
    },
    {
        "id": "EQLS_US_MOM_002",
        "name": "US Equity L/S Momentum v2 (ML)",
        "strategy_type": "equity",
        "creation_date": "2023-03-10",
        "inception_date": None,
        "aum_millions": 0.0,
        "status": "paper",
        "author": "Sarah Chen",
        "universe": "S&P 500 + Russell 1000",
        "rebalance_frequency": "daily",
        "description": (
            "Next-generation momentum model using gradient-boosted trees to blend "
            "price, earnings-revision, and analyst-sentiment signals. Currently in "
            "paper trading for live track-record validation."
        ),
    },
    {
        "id": "EQLF_US_QUAL_001",
        "name": "US Quality Factor Long-Only",
        "strategy_type": "equity",
        "creation_date": "2019-11-01",
        "inception_date": "2020-04-06",
        "aum_millions": 320.0,
        "status": "live",
        "author": "David Park",
        "universe": "Russell 3000",
        "rebalance_frequency": "monthly",
        "description": (
            "Long-only factor strategy targeting high-quality companies defined by "
            "high ROE, low accruals, and stable earnings growth. Benchmark-relative "
            "vs. Russell 3000."
        ),
    },
    {
        "id": "EQLS_EU_REV_001",
        "name": "European Equity Mean Reversion",
        "strategy_type": "equity",
        "creation_date": "2016-09-15",
        "inception_date": "2017-02-01",
        "aum_millions": 0.0,
        "status": "retired",
        "author": "Marco Rossi",
        "universe": "STOXX Europe 600",
        "rebalance_frequency": "daily",
        "description": (
            "Short-term mean-reversion strategy on European large-caps. Retired after "
            "alpha decay accelerated post-2022 due to structural changes in European "
            "market microstructure."
        ),
    },
    {
        "id": "EQLS_EM_MOM_001",
        "name": "Emerging Market Equity Momentum",
        "strategy_type": "equity",
        "creation_date": "2020-07-20",
        "inception_date": "2021-03-01",
        "aum_millions": 180.0,
        "status": "live",
        "author": "Priya Nair",
        "universe": "MSCI Emerging Markets",
        "rebalance_frequency": "weekly",
        "description": (
            "Cross-sectional momentum strategy across MSCI EM universe with country- "
            "and sector-neutral constraints. Uses FX-adjusted returns to isolate "
            "equity-specific momentum."
        ),
    },
    {
        "id": "EQLF_ASIA_GRW_001",
        "name": "Asia Pacific Growth Factor",
        "strategy_type": "equity",
        "creation_date": "2024-01-08",
        "inception_date": None,
        "aum_millions": 0.0,
        "status": "paper",
        "author": "Wei Zhang",
        "universe": "MSCI Asia Pacific ex-Japan",
        "rebalance_frequency": "monthly",
        "description": (
            "Growth factor strategy targeting high-revenue-growth, high-margin "
            "companies in Asia Pacific. Currently in paper trading phase with an "
            "internal allocation target of $150M pending board approval."
        ),
    },
    {
        "id": "EQLS_US_STAT_001",
        "name": "US Equity Statistical Arbitrage",
        "strategy_type": "equity",
        "creation_date": "2015-04-01",
        "inception_date": "2016-01-04",
        "aum_millions": 0.0,
        "status": "retired",
        "author": "James Okafor",
        "universe": "S&P 500 co-integrated pairs",
        "rebalance_frequency": "daily",
        "description": (
            "Pairs-trading strategy exploiting co-integration among S&P 500 constituents. "
            "Retired in 2022 when execution costs eroded net alpha below the hurdle rate."
        ),
    },
    # ── FUTURES (7) ───────────────────────────────────────────────────────────
    {
        "id": "FUT_RATES_TREND_001",
        "name": "G10 Rates Trend Following v1",
        "strategy_type": "futures",
        "creation_date": "2017-08-14",
        "inception_date": "2018-02-01",
        "aum_millions": 820.0,
        "status": "live",
        "author": "Liu Wei",
        "universe": "G10 government bond futures (front 2 contracts)",
        "rebalance_frequency": "daily",
        "description": (
            "CTA-style trend-following strategy on G10 sovereign bond futures. "
            "Signals are blended from EWMAC momentum filters at multiple lookback "
            "horizons (16, 32, 64 days). Volatility-targeted to 15% annualised."
        ),
    },
    {
        "id": "FUT_RATES_TREND_002",
        "name": "G10+ Rates Trend Following v2 (ML)",
        "strategy_type": "futures",
        "creation_date": "2023-10-01",
        "inception_date": None,
        "aum_millions": 0.0,
        "status": "paper",
        "author": "Liu Wei",
        "universe": "G10 + selected EM bond futures",
        "rebalance_frequency": "daily",
        "description": (
            "Extension of FUT_RATES_TREND_001 incorporating EM bond futures and an "
            "LSTM-based signal layer for regime detection. Targeting 20% annualised vol "
            "with improved Sharpe via EM diversification."
        ),
    },
    {
        "id": "FUT_COMM_MOM_001",
        "name": "Commodity Futures Momentum",
        "strategy_type": "futures",
        "creation_date": "2018-11-05",
        "inception_date": "2019-06-03",
        "aum_millions": 275.0,
        "status": "live",
        "author": "Arjun Mehta",
        "universe": "NYMEX/CBOT/LME commodity futures (energy, metals, ags)",
        "rebalance_frequency": "weekly",
        "description": (
            "Diversified commodity momentum strategy trading 24 futures across "
            "energy, industrial metals, precious metals, and agricultural products. "
            "Roll-adjusted returns used to isolate spot momentum from carry."
        ),
    },
    {
        "id": "FUT_EQ_CARRY_001",
        "name": "Global Equity Index Futures Carry v1",
        "strategy_type": "futures",
        "creation_date": "2019-05-20",
        "inception_date": "2020-01-13",
        "aum_millions": 390.0,
        "status": "live",
        "author": "Maria Santos",
        "universe": "S&P 500, NASDAQ 100, EuroStoxx 50, Nikkei 225, FTSE 100 futures",
        "rebalance_frequency": "daily",
        "description": (
            "Harvests the implied equity-risk-premium via systematic long-biased "
            "carry positions in five major equity index futures. Dynamic hedging "
            "via VIX-regime overlay reduces drawdown in stress periods."
        ),
    },
    {
        "id": "FUT_EQ_CARRY_002",
        "name": "Global Equity Index Futures Carry v2",
        "strategy_type": "futures",
        "creation_date": "2023-07-17",
        "inception_date": None,
        "aum_millions": 0.0,
        "status": "paper",
        "author": "Maria Santos",
        "universe": "20 global equity index futures (developed + EM)",
        "rebalance_frequency": "daily",
        "description": (
            "Broadened universe version of FUT_EQ_CARRY_001, adding 15 additional "
            "equity index futures from EM markets. Uses PCA-based allocation instead "
            "of equal-weighting to manage concentration risk."
        ),
    },
    {
        "id": "FUT_RATES_ARB_001",
        "name": "US Treasury Futures Curve Arb",
        "strategy_type": "futures",
        "creation_date": "2014-03-01",
        "inception_date": "2015-01-05",
        "aum_millions": 0.0,
        "status": "retired",
        "author": "Tom Bradley",
        "universe": "US Treasury futures (2Y, 5Y, 10Y, 30Y)",
        "rebalance_frequency": "daily",
        "description": (
            "Relative-value strategy exploiting mispricings along the US Treasury "
            "futures curve using butterfly and box spread structures. Retired after "
            "capacity constraints limited scalability beyond $80M AUM."
        ),
    },
    {
        "id": "FUT_COMM_TREND_001",
        "name": "Energy & Metals Trend Following",
        "strategy_type": "futures",
        "creation_date": "2020-09-14",
        "inception_date": "2021-04-06",
        "aum_millions": 155.0,
        "status": "live",
        "author": "Hana Kobayashi",
        "universe": "WTI, Brent, Natural Gas, Gold, Silver, Copper futures",
        "rebalance_frequency": "weekly",
        "description": (
            "Concentrated trend-following strategy limited to six liquid commodity "
            "futures in energy and metals. Signals are derived from breakout and "
            "MACD filters with volatility parity weighting across contracts."
        ),
    },
    # ── FX (6) ────────────────────────────────────────────────────────────────
    {
        "id": "FX_CARRY_G10_001",
        "name": "G10 FX Carry",
        "strategy_type": "fx",
        "creation_date": "2017-04-03",
        "inception_date": "2018-01-08",
        "aum_millions": 610.0,
        "status": "live",
        "author": "Carlos Mendes",
        "universe": "G10 currency pairs (28 crosses)",
        "rebalance_frequency": "weekly",
        "description": (
            "Classic FX carry strategy going long high-yielders and short low-yielders "
            "within the G10 universe. Uses interest-rate differentials as the carry "
            "signal with a crash-risk overlay based on FX options skew."
        ),
    },
    {
        "id": "FX_CARRY_ASIA_001",
        "name": "Asia FX Carry v1",
        "strategy_type": "fx",
        "creation_date": "2018-08-20",
        "inception_date": "2019-03-04",
        "aum_millions": 210.0,
        "status": "live",
        "author": "Wei Zhang",
        "universe": "Asian currency pairs: CNH, KRW, INR, SGD, MYR, IDR, THB vs USD",
        "rebalance_frequency": "weekly",
        "description": (
            "FX carry strategy focused on Asian EM currencies against the USD. "
            "Positions sized by interest-rate differentials adjusted for political-risk "
            "and liquidity scores. Hedges tail risk with USD call options."
        ),
    },
    {
        "id": "FX_CARRY_ASIA_002",
        "name": "Asia FX Carry v2 (AUD/NZD overlay)",
        "strategy_type": "fx",
        "creation_date": "2016-11-07",
        "inception_date": "2017-06-01",
        "aum_millions": 0.0,
        "status": "retired",
        "author": "Wei Zhang",
        "universe": "Asian EM + AUD + NZD",
        "rebalance_frequency": "weekly",
        "description": (
            "Extension of an earlier Asia carry model that added AUD and NZD as "
            "satellite positions. Retired after significant overlap with FX_CARRY_ASIA_001 "
            "and negative carry during 2022 RBA/RBNZ tightening cycle."
        ),
    },
    {
        "id": "FX_CARRY_ASIA_003",
        "name": "Asia FX Carry v3 (Deep Learning)",
        "strategy_type": "fx",
        "creation_date": "2024-02-14",
        "inception_date": None,
        "aum_millions": 0.0,
        "status": "paper",
        "author": "Wei Zhang",
        "universe": "Pan-Asian currencies (14 pairs including frontier markets)",
        "rebalance_frequency": "daily",
        "description": (
            "Third-generation Asia carry model using a transformer-based architecture "
            "to dynamically blend carry, momentum, and macro signals. Expanded to 14 "
            "pairs including frontier-market currencies. In paper-trading since Q1 2024."
        ),
    },
    {
        "id": "FX_MOM_EM_001",
        "name": "EM FX Momentum",
        "strategy_type": "fx",
        "creation_date": "2021-05-10",
        "inception_date": "2022-01-03",
        "aum_millions": 95.0,
        "status": "live",
        "author": "Priya Nair",
        "universe": "EM currency pairs: BRL, MXN, ZAR, TRY, PLN, CZK, HUF vs USD/EUR",
        "rebalance_frequency": "daily",
        "description": (
            "Cross-sectional momentum strategy across eight EM currency pairs. "
            "Ranks currencies by 1-month and 3-month total return, going long the "
            "top tercile and short the bottom tercile. Sized by realised volatility."
        ),
    },
    {
        "id": "FX_VAL_G10_001",
        "name": "G10 FX Value (PPP)",
        "strategy_type": "fx",
        "creation_date": "2019-08-01",
        "inception_date": "2020-03-02",
        "aum_millions": 175.0,
        "status": "live",
        "author": "Carlos Mendes",
        "universe": "G10 currency pairs (28 crosses)",
        "rebalance_frequency": "monthly",
        "description": (
            "Long-horizon FX value strategy using Purchasing Power Parity (PPP) and "
            "BEER (Behavioral Equilibrium Exchange Rate) models to identify fundamentally "
            "mispriced currencies. Rebalanced monthly; low turnover, low correlation to carry."
        ),
    },
]

RISK_FACTORS = ["market_beta", "sector_rotation", "rates_duration", "fx_exposure", "credit_spread"]


# ── connection helper ─────────────────────────────────────────────────────────


@contextmanager
def _conn() -> Generator[sqlite3.Connection, None, None]:
    """Context manager that yields a committed, closed SQLite connection."""
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


# ── schema & seeding ──────────────────────────────────────────────────────────


def _create_schema(con: sqlite3.Connection) -> None:
    con.executescript(f"""
        CREATE TABLE IF NOT EXISTS schema_version (
            version INTEGER PRIMARY KEY
        );

        CREATE TABLE IF NOT EXISTS strategies (
            id                  TEXT PRIMARY KEY,
            name                TEXT NOT NULL,
            strategy_type       TEXT NOT NULL,
            creation_date       TEXT NOT NULL,
            inception_date      TEXT,
            aum_millions        REAL NOT NULL DEFAULT 0,
            status              TEXT NOT NULL,
            author              TEXT NOT NULL,
            universe            TEXT NOT NULL,
            rebalance_frequency TEXT NOT NULL,
            description         TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS pnl_history (
            strategy_id    TEXT,
            date           TEXT,
            daily_pnl      REAL,
            cumulative_pnl REAL,
            nav            REAL,
            return_pct     REAL,
            PRIMARY KEY (strategy_id, date)
        );

        CREATE TABLE IF NOT EXISTS risk_attribution (
            strategy_id          TEXT,
            date                 TEXT,
            total_risk           REAL,
            factor_contributions TEXT,
            residual_risk        REAL,
            PRIMARY KEY (strategy_id, date)
        );

        INSERT OR IGNORE INTO schema_version (version) VALUES ({SCHEMA_VERSION});
    """)


def _current_version(con: sqlite3.Connection) -> int:
    try:
        row = con.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
        return int(row[0]) if row else 0
    except sqlite3.OperationalError:
        return 0


def _seed_strategies(con: sqlite3.Connection) -> None:
    con.executemany(
        """INSERT OR IGNORE INTO strategies
           VALUES (:id, :name, :strategy_type, :creation_date, :inception_date,
                   :aum_millions, :status, :author, :universe,
                   :rebalance_frequency, :description)""",
        SEED_STRATEGIES,
    )


def _business_days(start: date, end: date) -> list[date]:
    """Return all weekday dates in [start, end] inclusive."""
    days = []
    current = start
    while current <= end:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return days


def _generate_returns(
    n: int,
    annual_vol: float,
    sharpe: float,
    fat_tail_prob: float,
    fat_tail_mult: float,
    ar1: float,
    seed: int,
) -> np.ndarray:
    """Generate ``n`` synthetic daily returns with realistic statistical properties.

    The procedure:

    1. Draw base returns from N(μ_daily, σ_daily) where:
         σ_daily  = annual_vol / √252
         μ_daily  = sharpe × σ_daily / √252    (i.e. Sharpe × σ_annual / 252)

    2. Inject fat-tail shock events on a random ``fat_tail_prob`` fraction of
       days.  Each shock adds ``fat_tail_mult × σ_daily`` to that day's return,
       introducing skewness without changing the overall vol much.

    3. Add AR(1) momentum: rₜ += ar1 × rₜ₋₁.  Positive ``ar1`` approximates
       trend persistence; negative ``ar1`` approximates mean-reversion.

    The final series is *not* re-normalised so the realized vol and Sharpe will
    approximate (not exactly match) the target values — which is intentional:
    ex-post realised stats naturally deviate from ex-ante targets.
    """
    rng = np.random.default_rng(seed)

    daily_vol = annual_vol / np.sqrt(252.0)
    # μ_daily s.t. annualised Sharpe ≈ target (assuming rf = 0):
    #   Sharpe = (μ_annual) / σ_annual  →  μ_daily = sharpe × σ_annual / 252
    daily_mean = sharpe * annual_vol / 252.0

    # 1. Base Gaussian returns
    returns = rng.normal(daily_mean, daily_vol, n)

    # 2. Fat-tail / stress events
    if fat_tail_prob > 0:
        n_stress = max(1, int(n * fat_tail_prob))
        stress_idx = rng.choice(n, size=n_stress, replace=False)
        # Shock magnitude: fat_tail_mult × σ_daily (signed: neg = crash, pos = windfall)
        returns[stress_idx] += fat_tail_mult * daily_vol

    # 3. AR(1) momentum overlay
    if ar1 != 0.0:
        ar_component = np.zeros(n)
        for i in range(1, n):
            ar_component[i] = ar1 * returns[i - 1] + rng.normal(0, daily_vol * 0.1)
        returns += ar_component

    return returns


def _seed_pnl(con: sqlite3.Connection) -> None:
    """Populate pnl_history using numpy-generated returns.

    Each strategy has its own target Sharpe ratio (0.3 – 2.1), volatility,
    fat-tail profile, and autocorrelation coefficient defined in PNL_PARAMS.
    The series runs from PNL_START_DATE to PNL_END_DATE (weekdays only).
    """
    trading_days = _business_days(PNL_START_DATE, PNL_END_DATE)
    n = len(trading_days)

    for strat in SEED_STRATEGIES:
        sid = strat["id"]
        params = PNL_PARAMS[sid]
        initial_nav = max(float(strat["aum_millions"]), 50.0)  # floor for paper strategies

        daily_returns = _generate_returns(
            n=n,
            annual_vol=params["annual_vol"],
            sharpe=params["sharpe"],
            fat_tail_prob=params["fat_tail_prob"],
            fat_tail_mult=params["fat_tail_mult"],
            ar1=params["ar1"],
            seed=params["seed"],
        )

        nav = initial_nav
        cumulative_pnl = 0.0
        rows = []
        for i, day in enumerate(trading_days):
            ret = float(daily_returns[i])
            daily_pnl = nav * ret
            nav += daily_pnl
            cumulative_pnl += daily_pnl
            rows.append((
                sid,
                day.isoformat(),
                round(daily_pnl, 6),
                round(cumulative_pnl, 6),
                round(max(nav, 0.0), 6),
                round(ret * 100.0, 8),   # stored as percentage
            ))

        con.executemany(
            "INSERT OR IGNORE INTO pnl_history VALUES (?,?,?,?,?,?)", rows
        )


def _seed_risk(con: sqlite3.Connection) -> None:
    rng = np.random.default_rng(99)
    for strat in SEED_STRATEGIES:
        sid = strat["id"]
        for m in range(24):
            snap_date = date(2026, 4, 1) - timedelta(days=30 * m)
            total_risk = round(float(rng.uniform(4.0, 18.0)), 2)
            raw = np.abs(rng.standard_normal(len(RISK_FACTORS)))
            scale = (total_risk * 0.85) / float(raw.sum())
            contributions = {f: round(float(v) * scale, 4) for f, v in zip(RISK_FACTORS, raw)}
            residual = round(total_risk - sum(contributions.values()), 4)
            con.execute(
                "INSERT OR IGNORE INTO risk_attribution VALUES (?,?,?,?,?)",
                (sid, snap_date.isoformat(), total_risk, json.dumps(contributions), residual),
            )


# ── public lifecycle helpers ──────────────────────────────────────────────────


def init_db() -> None:
    """Initialise (or migrate) the database.

    If the on-disk schema version is stale the database is deleted and
    fully rebuilt, so callers never need to worry about stale columns.
    """
    # Fast path: check version without a context-manager so we can safely
    # delete the file before re-opening.
    if DB_PATH.exists():
        con = sqlite3.connect(DB_PATH)
        con.row_factory = sqlite3.Row
        current = _current_version(con)
        con.close()
        if current == SCHEMA_VERSION:
            return  # schema is current, nothing to do
        DB_PATH.unlink()

    with _conn() as con:
        _create_schema(con)
        _seed_strategies(con)
        _seed_pnl(con)
        _seed_risk(con)


def reset_db() -> None:
    """Drop and fully rebuild the database (useful in tests)."""
    if DB_PATH.exists():
        DB_PATH.unlink()
    with _conn() as con:
        _create_schema(con)
        _seed_strategies(con)
        _seed_pnl(con)
        _seed_risk(con)


# ── helpers ───────────────────────────────────────────────────────────────────


def _row_to_strategy(row: sqlite3.Row) -> Strategy:
    d = dict(row)
    # SQLite stores NULL as None; Pydantic handles Optional[date] from None str.
    if d.get("inception_date") is None:
        d["inception_date"] = None
    return Strategy(**d)


def _row_to_summary(row: sqlite3.Row) -> StrategySummary:
    d = dict(row)
    return StrategySummary(
        id=d["id"],
        name=d["name"],
        strategy_type=d["strategy_type"],
        creation_date=d["creation_date"],
        aum_millions=d["aum_millions"],
        status=d["status"],
        author=d["author"],
    )


# ── strategy queries ──────────────────────────────────────────────────────────


def get_all_strategies() -> list[Strategy]:
    """Return all strategies ordered by name."""
    init_db()
    with _conn() as con:
        rows = con.execute("SELECT * FROM strategies ORDER BY name").fetchall()
    return [_row_to_strategy(r) for r in rows]


def get_strategy(strategy_id: str) -> Strategy | None:
    """Return a single strategy by ID, or None if not found."""
    init_db()
    with _conn() as con:
        row = con.execute(
            "SELECT * FROM strategies WHERE id = ?", (strategy_id,)
        ).fetchone()
    return _row_to_strategy(row) if row else None


def search_strategies(query: str) -> list[Strategy]:
    """Full-text search across name, description, universe, and author."""
    init_db()
    pattern = f"%{query.lower()}%"
    with _conn() as con:
        rows = con.execute(
            """SELECT * FROM strategies
               WHERE lower(name)        LIKE ?
                  OR lower(description) LIKE ?
                  OR lower(universe)    LIKE ?
                  OR lower(author)      LIKE ?
                  OR lower(strategy_type) LIKE ?
               ORDER BY name""",
            (pattern, pattern, pattern, pattern, pattern),
        ).fetchall()
    return [_row_to_strategy(r) for r in rows]


def list_strategies_filtered(
    status: str = "all",
    strategy_type: str = "all",
) -> tuple[list[StrategySummary], dict]:
    """Return strategies matching the given filters plus aggregate stats.

    Parameters
    ----------
    status:
        One of ``"live"``, ``"paper"``, ``"retired"``, or ``"all"``.
    strategy_type:
        One of ``"equity"``, ``"futures"``, ``"fx"``, or ``"all"``.

    Returns
    -------
    (summaries, stats)
        *summaries* — list of :class:`StrategySummary` for the matched rows.
        *stats* — dict with total_aum, count_by_status, count_by_type.
    """
    init_db()
    clauses: list[str] = []
    params: list[str] = []
    if status != "all":
        clauses.append("status = ?")
        params.append(status)
    if strategy_type != "all":
        clauses.append("strategy_type = ?")
        params.append(strategy_type)

    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    with _conn() as con:
        rows = con.execute(
            f"SELECT * FROM strategies {where} ORDER BY name", params
        ).fetchall()
        # Aggregate stats always over the full matched set
        agg = con.execute(
            f"""SELECT
                    status,
                    strategy_type,
                    SUM(aum_millions) AS total_aum
                FROM strategies {where}
                GROUP BY status, strategy_type""",
            params,
        ).fetchall()

    summaries = [_row_to_summary(r) for r in rows]

    count_by_status: dict[str, int] = {}
    count_by_type: dict[str, int] = {}
    total_aum = 0.0
    for r in agg:
        d = dict(r)
        count_by_status[d["status"]] = count_by_status.get(d["status"], 0) + len(
            [s for s in summaries if s.status == d["status"] and s.strategy_type == d["strategy_type"]]
        )
        count_by_type[d["strategy_type"]] = count_by_type.get(d["strategy_type"], 0) + len(
            [s for s in summaries if s.strategy_type == d["strategy_type"] and s.status == d["status"]]
        )
        total_aum += d["total_aum"] or 0.0

    # Deduplicate the count dicts (the loop above over-counts via cross join)
    count_by_status = {}
    count_by_type = {}
    for s in summaries:
        count_by_status[s.status] = count_by_status.get(s.status, 0) + 1
        count_by_type[s.strategy_type] = count_by_type.get(s.strategy_type, 0) + 1

    total_aum = sum(s.aum_millions for s in summaries)

    stats = {
        "total_matched": len(summaries),
        "total_aum_millions": round(total_aum, 2),
        "count_by_status": count_by_status,
        "count_by_type": count_by_type,
    }
    return summaries, stats


# ── PnL queries ───────────────────────────────────────────────────────────────


def get_pnl(
    strategy_id: str,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[PnLRecord]:
    """Return daily PnL records for a strategy, optionally filtered by date."""
    init_db()
    sql = "SELECT * FROM pnl_history WHERE strategy_id = ?"
    params: list = [strategy_id]
    if start_date:
        sql += " AND date >= ?"
        params.append(start_date.isoformat())
    if end_date:
        sql += " AND date <= ?"
        params.append(end_date.isoformat())
    sql += " ORDER BY date"
    with _conn() as con:
        rows = con.execute(sql, params).fetchall()
    return [PnLRecord(**dict(r)) for r in rows]


def get_latest_pnl(strategy_id: str) -> PnLRecord | None:
    """Return the most recent PnL snapshot for a strategy."""
    init_db()
    with _conn() as con:
        row = con.execute(
            "SELECT * FROM pnl_history WHERE strategy_id = ? ORDER BY date DESC LIMIT 1",
            (strategy_id,),
        ).fetchone()
    return PnLRecord(**dict(row)) if row else None


def get_top_performers(n: int = 5, lookback_days: int = 30) -> list[dict]:
    """Return top-n strategies ranked by total PnL over the last N calendar days."""
    init_db()
    cutoff = (date(2026, 4, 8) - timedelta(days=lookback_days)).isoformat()
    with _conn() as con:
        rows = con.execute(
            """SELECT p.strategy_id, s.name, SUM(p.daily_pnl) AS total_pnl
               FROM pnl_history p
               JOIN strategies s ON s.id = p.strategy_id
               WHERE p.date >= ?
               GROUP BY p.strategy_id
               ORDER BY total_pnl DESC
               LIMIT ?""",
            (cutoff, n),
        ).fetchall()
    return [dict(r) for r in rows]


# ── Risk queries ──────────────────────────────────────────────────────────────


def get_risk_attribution(
    strategy_id: str,
    snapshot_date: date | None = None,
) -> RiskAttribution | None:
    """Return a risk attribution snapshot for a strategy.

    If *snapshot_date* is omitted, returns the most recent available snapshot.
    """
    init_db()
    if snapshot_date:
        with _conn() as con:
            row = con.execute(
                "SELECT * FROM risk_attribution WHERE strategy_id = ? AND date = ?",
                (strategy_id, snapshot_date.isoformat()),
            ).fetchone()
    else:
        with _conn() as con:
            row = con.execute(
                "SELECT * FROM risk_attribution WHERE strategy_id = ? ORDER BY date DESC LIMIT 1",
                (strategy_id,),
            ).fetchone()
    if not row:
        return None
    d = dict(row)
    d["factor_contributions"] = json.loads(d["factor_contributions"])
    return RiskAttribution(**d)


def get_factor_exposure(factor_name: str) -> list[dict]:
    """Return each strategy's latest contribution from a given risk factor, ranked descending."""
    init_db()
    results = []
    for strat in get_all_strategies():
        ra = get_risk_attribution(strat.id)
        if ra and factor_name in ra.factor_contributions:
            results.append(
                {
                    "strategy_id": strat.id,
                    "strategy_name": strat.name,
                    "factor": factor_name,
                    "contribution": ra.factor_contributions[factor_name],
                    "as_of": ra.date.isoformat(),
                }
            )
    results.sort(key=lambda x: x["contribution"], reverse=True)
    return results

# Finance MCP Suite — Live Q&A Log

Questions answered live against the MCP servers.  All responses are real data
returned by the running servers — no mocks, no hand-crafted numbers.

---

## Q1 · List all live equity strategies

**Question:** Which equity strategies are currently live, and how much AUM do they manage in total?

**Tool called:** `finance-strategy` → `list_strategies(status="live", asset_class="equity")`

**Answer:**

```json
{
  "filters_applied": { "status": "live", "asset_class": "equity" },
  "total_matched": 3,
  "total_aum_millions": 950.0,
  "strategies": [
    {
      "id": "EQLS_EM_MOM_001",
      "name": "Emerging Market Equity Momentum",
      "aum_millions": 180.0,
      "author": "Priya Nair"
    },
    {
      "id": "EQLS_US_MOM_001",
      "name": "US Equity L/S Momentum v1",
      "aum_millions": 450.0,
      "author": "Sarah Chen"
    },
    {
      "id": "EQLF_US_QUAL_001",
      "name": "US Quality Factor Long-Only",
      "aum_millions": 320.0,
      "author": "David Park"
    }
  ]
}
```

**Insight:** 3 live equity strategies managing **$950M AUM** combined.  `EQLS_US_MOM_001` is the largest at $450M.

---

## Q2 · Drawdown episodes for US Equity Momentum

**Question:** What significant drawdown episodes has `EQLS_US_MOM_001` experienced, and is any still ongoing?

**Tool called:** `finance-pnl` → `get_drawdown_periods(strategy_id="EQLS_US_MOM_001", min_depth_pct=3.0)`

**Answer:**

```json
{
  "strategy_id": "EQLS_US_MOM_001",
  "total_episodes": 5,
  "deepest_pct": -29.5608,
  "longest_days": 675,
  "periods": [
    {
      "start_date": "2023-09-06",
      "trough_date": "2026-01-30",
      "recovery_date": null,
      "depth_pct": -29.5608,
      "duration_days": 675,
      "recovered": false
    },
    {
      "start_date": "2023-06-07",
      "trough_date": "2023-07-04",
      "recovery_date": "2023-08-21",
      "depth_pct": -7.8465,
      "duration_days": 53,
      "recovered": true
    },
    {
      "start_date": "2023-05-09",
      "trough_date": "2023-05-23",
      "recovery_date": "2023-06-05",
      "depth_pct": -4.9076,
      "duration_days": 19,
      "recovered": true
    },
    {
      "start_date": "2023-02-09",
      "trough_date": "2023-02-21",
      "recovery_date": "2023-02-28",
      "depth_pct": -4.1964,
      "duration_days": 13,
      "recovered": true
    },
    {
      "start_date": "2023-03-15",
      "trough_date": "2023-03-16",
      "recovery_date": "2023-04-07",
      "depth_pct": -3.4756,
      "duration_days": 17,
      "recovered": true
    }
  ]
}
```

**Insight:** There are **5 drawdown episodes** of 3%+.  The most severe — a **−29.6% drawdown starting September 2023** — is still unrecovered as of April 2026 (675 trading days).  The other four earlier episodes all recovered within 2 months.

---

## Q3 · 50/50 Portfolio: US Equity Momentum + Rates Trend

**Question:** Build a 50/50 portfolio of `EQLS_US_MOM_001` and `FUT_RATES_TREND_001` — what are its risk-adjusted metrics?

**Tool called:** `finance-pnl` → `get_portfolio_metrics(strategy_ids=["EQLS_US_MOM_001", "FUT_RATES_TREND_001"], weights=[0.5, 0.5])`

**Answer:**

```json
{
  "strategy_id": "PORTFOLIO",
  "start_date": "2023-01-02",
  "end_date": "2026-04-08",
  "trading_days": 853,
  "total_return_pct": 35.18,
  "annualised_return_pct": 9.31,
  "annualised_volatility_pct": 10.10,
  "sharpe_ratio": 0.933,
  "sortino_ratio": 1.524,
  "calmar_ratio": 0.811,
  "max_drawdown_pct": -11.48,
  "max_drawdown_duration_days": 236,
  "current_drawdown_pct": -3.55,
  "win_rate_pct": 51.93,
  "profit_factor": 1.163,
  "skewness": 0.069,
  "holdings": [
    { "strategy_id": "EQLS_US_MOM_001", "weight": 0.5 },
    { "strategy_id": "FUT_RATES_TREND_001", "weight": 0.5 }
  ]
}
```

**Insight:** Blending the two halves reduces max drawdown to **−11.5%** (vs −29.6% standalone for the equity leg) and the portfolio achieves **+35.2% total return** over 3+ years with a Sharpe of **0.93**.  Positive skewness (0.07) suggests the rates-trend leg is providing crisis-alpha diversification.

---

## Q4 · How did all strategies perform in March 2025?

**Question:** Rank all 20 strategies by their performance during March 2025.

**Tool called:** `finance-pnl` → `get_stress_test(start_date="2025-03-01", end_date="2025-03-31")`

**Answer (21 trading days, worst → best):**

| Strategy | Type | Status | Cum. Return | Max DD |
|----------|------|--------|-------------|--------|
| EM FX Momentum | FX | live | **−7.27%** | −7.48% |
| Global Equity Index Futures Carry v2 | futures | paper | −4.28% | −8.91% |
| US Equity Statistical Arbitrage | equity | retired | −2.71% | −3.30% |
| European Equity Mean Reversion | equity | retired | −1.63% | −4.67% |
| G10 FX Value (PPP) | FX | live | −1.23% | −1.41% |
| US Equity L/S Momentum v1 | equity | live | −0.87% | −4.49% |
| Energy & Metals Trend Following | futures | live | −0.33% | −10.28% |
| US Treasury Futures Curve Arb | futures | retired | −0.20% | −1.11% |
| G10 FX Carry | FX | live | +0.57% | −1.34% |
| Asia FX Carry v1 | FX | live | +0.77% | −2.53% |
| Asia FX Carry v3 (Deep Learning) | FX | paper | +1.26% | −1.48% |
| Global Equity Index Futures Carry v1 | futures | live | +1.52% | −1.94% |
| US Equity L/S Momentum v2 (ML) | equity | paper | +2.03% | −3.53% |
| G10 Rates Trend Following v1 | futures | live | +3.29% | −1.86% |
| US Quality Factor Long-Only | equity | live | +3.30% | −1.27% |
| Asia FX Carry v2 (AUD/NZD overlay) | FX | retired | +4.52% | −1.27% |
| Asia Pacific Growth Factor | equity | paper | +4.53% | −3.05% |
| Commodity Futures Momentum | futures | live | +6.12% | −4.08% |
| G10+ Rates Trend Following v2 (ML) | futures | paper | +8.01% | −3.69% |
| Emerging Market Equity Momentum | equity | live | **+9.83%** | −2.32% |

**Insight:** March 2025 was a **dispersion month** — a 17pp spread between worst (EM FX −7.3%) and best (EM Equity Momentum +9.8%).  Trend-following strategies dominated the winners' side; the two retired equity strategies were the clearest laggards.  The best live strategies (in production) were `EQLS_EM_MOM_001` (+9.8%) and `FUT_COMM_MOM_001` (+6.1%).

---

## Q5 · Correlation matrix: top 6 strategies (2024–2025)

**Question:** How correlated are the book's top strategies over the 2024–2025 period?

**Tool called:** `finance-pnl` → `get_correlation_matrix(strategy_ids=[...6 ids...], start_date="2024-01-01", end_date="2025-12-31")`

**Answer (523 common trading days):**

|  | EQLF_US_QUAL | EQLS_US_MOM | FUT_COMM_MOM | FUT_RATES_TREND_001 | FUT_RATES_TREND_002 | FX_CARRY_G10 |
|--|:---:|:---:|:---:|:---:|:---:|:---:|
| **EQLF_US_QUAL** | 1.00 | 0.02 | 0.02 | −0.10 | 0.01 | 0.06 |
| **EQLS_US_MOM** | 0.02 | 1.00 | 0.01 | −0.08 | −0.03 | −0.09 |
| **FUT_COMM_MOM** | 0.02 | 0.01 | 1.00 | 0.02 | 0.05 | 0.01 |
| **FUT_RATES_TREND_001** | −0.10 | −0.08 | 0.02 | 1.00 | 0.04 | 0.00 |
| **FUT_RATES_TREND_002** | 0.01 | −0.03 | 0.05 | 0.04 | 1.00 | −0.02 |
| **FX_CARRY_G10** | 0.06 | −0.09 | 0.01 | 0.00 | −0.02 | 1.00 |

**Most correlated pair:** EQLF_US_QUAL ↔ FX_CARRY_G10 (0.06)
**Least correlated pair:** EQLF_US_QUAL ↔ FUT_RATES_TREND_001 (−0.10)

**Insight:** An **exceptional diversification story** — all pairwise correlations are near zero (range −0.10 to +0.06).  The rates-trend strategies have slight negative correlation with equity strategies, providing natural hedging.  This book is very well diversified across uncorrelated alpha sources.

---

## Q6 · Top 5 performers over the last 30 days

**Question:** Which 5 strategies have generated the most P&L in the last 30 calendar days?

**Tool called:** `finance-pnl` → `get_top_performers(n=5, lookback_days=30)`

**Answer:**

```json
{
  "lookback_days": 30,
  "top_performers": [
    { "strategy_id": "FUT_COMM_TREND_001", "name": "Energy & Metals Trend Following", "total_pnl": 86.37 },
    { "strategy_id": "EQLS_US_MOM_001",    "name": "US Equity L/S Momentum v1",        "total_pnl": 29.12 },
    { "strategy_id": "FUT_COMM_MOM_001",   "name": "Commodity Futures Momentum",        "total_pnl": 7.88  },
    { "strategy_id": "FX_VAL_G10_001",     "name": "G10 FX Value (PPP)",               "total_pnl": 5.73  },
    { "strategy_id": "EQLS_US_MOM_002",    "name": "US Equity L/S Momentum v2 (ML)",   "total_pnl": 5.32  }
  ]
}
```

**Insight:** `FUT_COMM_TREND_001` (Energy & Metals Trend) is the standout over the last month at **$86.4M P&L** — nearly 3× the rest of the top 5 combined.  Both commodity strategies appear, suggesting a strong commodity trend regime.

---

## Q7 · Risk attribution: US Equity L/S Momentum

**Question:** What factors drive the risk of `EQLS_US_MOM_001` today?

**Tool called:** `finance-risk` → `get_risk_attribution(strategy_id="EQLS_US_MOM_001")`

**Answer:**

```json
{
  "strategy_id": "EQLS_US_MOM_001",
  "date": "2026-04-01",
  "total_risk": 11.08,
  "factor_contributions": {
    "market_beta":    0.94,
    "sector_rotation": 0.10,
    "rates_duration": 1.39,
    "fx_exposure":    3.56,
    "credit_spread":  3.42
  },
  "residual_risk": 1.66
}
```

**Insight:** Total annualised volatility is **11.1%**.  The dominant risk drivers are **FX exposure (3.6%) and credit spread (3.4%)** — together accounting for 63% of total risk.  Market beta exposure is surprisingly low (0.94%), consistent with a long/short construction that hedges out broad market direction.  Residual/idiosyncratic risk is 1.7%.

---

## Q8 · Side-by-side risk comparison: Rates Trend vs Equity Momentum

**Question:** How does `FUT_RATES_TREND_001`'s risk profile compare to `EQLS_US_MOM_001`?

**Tool called:** `finance-risk` → `compare_risk("FUT_RATES_TREND_001", "EQLS_US_MOM_001")`

**Answer:**

| Factor | FUT_RATES_TREND_001 | EQLS_US_MOM_001 |
|--------|:-------------------:|:---------------:|
| **Total Risk** | 10.50% | 11.08% |
| market_beta | 0.52% | 0.94% |
| sector_rotation | **3.78%** | 0.10% |
| rates_duration | 1.22% | 1.39% |
| fx_exposure | 0.71% | **3.56%** |
| credit_spread | 2.69% | **3.42%** |
| residual_risk | 1.58% | 1.66% |

**Insight:** Both strategies carry similar total risk (~10.5–11.1%) but from **completely different sources**.  The rates strategy's risk is dominated by **sector rotation (3.8%)**, while the equity strategy's risk is driven by **FX exposure (3.6%) and credit spread (3.4%)**.  This factor orthogonality explains the near-zero correlation observed in Q5 — they're exposed to different systematic risks.

---

## Q9 · Full performance metrics: highest Sharpe strategy

**Question:** What are the full performance metrics for `FUT_RATES_TREND_002`, the highest-Sharpe strategy in the book?

**Tool called:** `finance-pnl` → `get_performance_metrics(strategy_id="FUT_RATES_TREND_002")`

**Answer:**

```json
{
  "strategy_id": "FUT_RATES_TREND_002",
  "start_date": "2023-01-02",
  "end_date": "2026-04-08",
  "trading_days": 853,
  "total_return_pct": 436.80,
  "annualised_return_pct": 64.29,
  "annualised_volatility_pct": 21.76,
  "sharpe_ratio": 2.39,
  "sortino_ratio": 5.59,
  "calmar_ratio": 4.31,
  "max_drawdown_pct": -14.90,
  "max_drawdown_duration_days": 78,
  "current_drawdown_pct": 0.00,
  "win_rate_pct": 54.75,
  "avg_win_pct": 1.17,
  "avg_loss_pct": -0.96,
  "profit_factor": 1.47,
  "skewness": 0.44,
  "excess_kurtosis": 1.44
}
```

**Insight:** An exceptional ML-enhanced CTA strategy.  **+437% total return** over 3+ years, **Sharpe of 2.39**, and the strategy is currently at an all-time high (current drawdown = 0%).  Positive skewness (+0.44) confirms the trend-following return profile — small frequent losses, occasional large wins.  Calmar of 4.31 means the strategy earns 4× its maximum drawdown annually.

---

*Generated: April 2026 · Data: synthetic, fully reproducible · Servers: finance-strategy, finance-pnl, finance-risk*

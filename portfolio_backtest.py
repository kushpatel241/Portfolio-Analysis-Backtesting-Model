#!/usr/bin/env python3
"""
Portfolio Backtesting Model
===========================

Builds a portfolio of 10-20 stocks, simulates its historical performance with
the chosen weighting and rebalancing rules, and compares it against a benchmark
(QQQ by default).

Reported metrics
----------------
Initial investment, final portfolio value, benchmark final value, total return,
CAGR, Sharpe ratio, max drawdown, alpha, beta, outperformance, and an overall
investment grade (Excellent / Good / Average / Poor).

Usage
-----
    pip install -r requirements.txt
    python portfolio_backtest.py          # prints the report in the terminal
    streamlit run app.py                  # opens the website version

Edit the "CUSTOM PORTFOLIO INPUTS" section below to change the portfolio for
the terminal version. The website has its own input form.

Methodology notes
-----------------
* Prices are split- and dividend-adjusted closes from Yahoo Finance, so returns
  are total returns (dividends reinvested).
* The portfolio is simulated by holding share counts day to day. Weights drift
  with prices between rebalances and are reset to target on the first trading
  day of each new month / quarter / year.
* Market-cap weighting uses each company's *current* shares outstanding times
  the price on each rebalance date. Historical share counts are not available
  from Yahoo, so this is an approximation (buybacks/issuance are ignored).
* Sharpe ratio and beta use daily returns, annualized with 252 trading days.
* Alpha is Jensen's alpha: the annualized intercept of a regression of the
  portfolio's daily excess returns on the benchmark's daily excess returns.
"""

from __future__ import annotations

import sys
import warnings
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

try:
    import yfinance as yf
except ImportError:  # pragma: no cover - dependency guard
    sys.exit("Missing dependency: install with `pip install -r requirements.txt`.")


# =============================================================================
# CUSTOM PORTFOLIO INPUTS
# =============================================================================

# Portfolio tickers (10-20 stocks)
TICKERS = [
    "AAPL", "MSFT", "NVDA", "HOOD", "GOOG", "META", "AVGO",
    "TSLA", "SPCX", "MU", "ORCL", "PLTR", "AMZN", "SNDK",
]

# Benchmark ticker. QQQ (Nasdaq-100) suits a tech-heavy portfolio like the one
# above; use "SPY" for a broad-market comparison.
BENCHMARK = "QQQ"

# Backtest period (YYYY-MM-DD). Set END_DATE = None to run up to today.
START_DATE = "2020-01-01"
END_DATE = None

# Starting capital in dollars
INITIAL_INVESTMENT = 10_000.00

# Weighting method: "equal", "market_cap", or "custom"
WEIGHTING_METHOD = "equal"

# Only used when WEIGHTING_METHOD = "custom". Weights are normalized to sum
# to 1, so you may enter percentages (e.g. 15) or fractions (e.g. 0.15).
CUSTOM_WEIGHTS = {
    "AAPL": 10, "MSFT": 10, "NVDA": 10, "HOOD": 4, "GOOG": 9,
    "META": 9, "AVGO": 8, "TSLA": 6, "SPCX": 3, "MU": 5, "ORCL": 5,
    "PLTR": 6, "AMZN": 9, "SNDK": 6,
}

# Rebalancing frequency: "none", "monthly", "quarterly", or "yearly"
REBALANCE_FREQUENCY = "quarterly"

# Annual risk-free rate as a decimal (0.04 = 4%)
RISK_FREE_RATE = 0.04

# Transaction cost per rebalance trade, in basis points of traded value
# (0 = frictionless). Applied to the initial purchase and every rebalance.
TRANSACTION_COST_BPS = 0.0

# What to do with a ticker that started trading after START_DATE (e.g. an IPO):
#   "join"  - buy it on its first trading day (the portfolio rebalances to
#             include it); until then its weight is spread over the others
#   "align" - move the start date forward until every ticker has data
#   "drop"  - remove those tickers and keep the original start date
MISSING_DATA_POLICY = "join"

# =============================================================================
# END OF INPUTS
# =============================================================================


MIN_STOCKS, MAX_STOCKS = 10, 20
TRADING_DAYS = 252
WEIGHTING_METHODS = ("equal", "market_cap", "custom")
REBALANCE_RULES = {"none": None, "monthly": "M", "quarterly": "Q", "yearly": "Y"}
MISSING_DATA_POLICIES = ("join", "align", "drop")


@dataclass
class Config:
    tickers: list[str]
    benchmark: str
    start: date
    end: date
    initial_investment: float
    weighting: str
    custom_weights: dict[str, float]
    rebalance: str
    risk_free_rate: float
    cost_bps: float = 0.0
    missing_policy: str = "join"


@dataclass
class Metrics:
    final_value: float
    total_return: float
    cagr: float
    volatility: float
    sharpe: float
    max_drawdown: float


@dataclass
class BacktestResult:
    config: Config
    tickers: list[str]                    # holdings actually used
    start_weights: pd.Series              # target weights on the first day
    joined: dict[str, pd.Timestamp]       # late listings -> first trading day
    portfolio_values: pd.Series
    benchmark_values: pd.Series
    portfolio: Metrics
    benchmark: Metrics
    alpha: float
    beta: float
    outperformance: float
    rebalances: int
    grade: str
    grade_breakdown: list[tuple[str, int]]
    warnings: list[str] = field(default_factory=list)

    @property
    def years(self) -> float:
        idx = self.portfolio_values.index
        return (idx[-1] - idx[0]).days / 365.25


# -----------------------------------------------------------------------------
# Configuration & validation
# -----------------------------------------------------------------------------

def _parse_date(value: str | date | None, default: date) -> date:
    if value is None or value == "":
        return default
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError(f"Invalid date {value!r}; expected YYYY-MM-DD.") from exc


def make_config(
    tickers: list[str],
    benchmark: str = "QQQ",
    start: str | date | None = "2020-01-01",
    end: str | date | None = None,
    initial_investment: float = 10_000.0,
    weighting: str = "equal",
    custom_weights: dict[str, float] | None = None,
    rebalance: str = "quarterly",
    risk_free_rate: float = 0.04,
    cost_bps: float = 0.0,
    missing_policy: str = "join",
) -> tuple[Config, list[str]]:
    """Validate and normalize inputs. Returns (config, warnings)."""
    notes: list[str] = []
    tickers = list(dict.fromkeys(t.strip().upper() for t in tickers if t and t.strip()))
    benchmark = benchmark.strip().upper()
    weighting = weighting.strip().lower()
    rebalance = rebalance.strip().lower()
    missing_policy = missing_policy.strip().lower()
    start_d = _parse_date(start, date.today())
    end_d = _parse_date(end, date.today())

    if not tickers:
        raise ValueError("Enter at least one ticker.")
    if not MIN_STOCKS <= len(tickers) <= MAX_STOCKS:
        notes.append(f"Portfolio has {len(tickers)} tickers; {MIN_STOCKS}-{MAX_STOCKS} is recommended.")
    if not benchmark:
        raise ValueError("Enter a benchmark ticker.")
    if benchmark in tickers:
        notes.append(f"Benchmark {benchmark} is also a portfolio holding.")
    if start_d >= end_d:
        raise ValueError(f"Start date ({start_d}) must be before end date ({end_d}).")
    if initial_investment <= 0:
        raise ValueError("Initial investment must be positive.")
    if weighting not in WEIGHTING_METHODS:
        raise ValueError(f"Weighting method must be one of {', '.join(WEIGHTING_METHODS)}.")
    if rebalance not in REBALANCE_RULES:
        raise ValueError(f"Rebalancing frequency must be one of {', '.join(REBALANCE_RULES)}.")
    if missing_policy not in MISSING_DATA_POLICIES:
        raise ValueError(f"Missing-data policy must be one of {', '.join(MISSING_DATA_POLICIES)}.")
    if not -0.05 <= risk_free_rate <= 0.25:
        raise ValueError("Risk-free rate looks wrong; enter it as a decimal (0.04 = 4%).")
    if cost_bps < 0:
        raise ValueError("Transaction cost cannot be negative.")

    custom = {k.strip().upper(): float(v) for k, v in (custom_weights or {}).items()}
    if weighting == "custom":
        missing = [t for t in tickers if t not in custom]
        extra = [t for t in custom if t not in tickers]
        if missing:
            raise ValueError(f"Custom weights are missing for: {', '.join(missing)}")
        if extra:
            notes.append(f"Ignoring custom weights for tickers not in the portfolio: {', '.join(extra)}")
        if any(custom[t] < 0 for t in tickers):
            raise ValueError("Custom weights cannot be negative (no short positions).")
        if sum(custom[t] for t in tickers) <= 0:
            raise ValueError("Custom weights must sum to a positive number.")

    cfg = Config(
        tickers=tickers,
        benchmark=benchmark,
        start=start_d,
        end=end_d,
        initial_investment=float(initial_investment),
        weighting=weighting,
        custom_weights=custom,
        rebalance=rebalance,
        risk_free_rate=float(risk_free_rate),
        cost_bps=float(cost_bps),
        missing_policy=missing_policy,
    )
    return cfg, notes


def config_from_inputs() -> tuple[Config, list[str]]:
    """Build the config from the CUSTOM PORTFOLIO INPUTS section."""
    return make_config(
        tickers=TICKERS,
        benchmark=BENCHMARK,
        start=START_DATE,
        end=END_DATE,
        initial_investment=INITIAL_INVESTMENT,
        weighting=WEIGHTING_METHOD,
        custom_weights=CUSTOM_WEIGHTS,
        rebalance=REBALANCE_FREQUENCY,
        risk_free_rate=RISK_FREE_RATE,
        cost_bps=TRANSACTION_COST_BPS,
        missing_policy=MISSING_DATA_POLICY,
    )


# -----------------------------------------------------------------------------
# Data
# -----------------------------------------------------------------------------

def download_prices(tickers: list[str], start: date, end: date) -> pd.DataFrame:
    """Return adjusted close prices (columns = tickers) from Yahoo Finance."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        raw = yf.download(
            tickers,
            start=start.isoformat(),
            end=(end + timedelta(days=1)).isoformat(),  # yfinance end is exclusive
            auto_adjust=True,
            progress=False,
            group_by="column",
            threads=True,
        )
    if raw is None or raw.empty:
        raise RuntimeError(
            "No price data returned from Yahoo Finance. Check the tickers, the dates, "
            "and your internet connection."
        )

    if isinstance(raw.columns, pd.MultiIndex):
        prices = raw["Close"]
    else:  # single ticker, older yfinance
        prices = raw[["Close"]].rename(columns={"Close": tickers[0]})

    prices = prices.reindex(columns=tickers)
    prices.index = pd.to_datetime(prices.index).tz_localize(None)
    return prices.sort_index()


def clean_prices(prices: pd.DataFrame, cfg: Config, notes: list[str]) -> pd.DataFrame:
    """Drop empty tickers and handle late-starting histories per the policy."""
    stock_cols = [t for t in cfg.tickers if t in prices.columns]

    no_data = [t for t in stock_cols if prices[t].dropna().empty]
    if no_data:
        notes.append(f"No price data for {', '.join(no_data)} - removed from the portfolio. "
                     "Check the ticker symbol.")
        stock_cols = [t for t in stock_cols if t not in no_data]
    if cfg.benchmark not in prices.columns or prices[cfg.benchmark].dropna().empty:
        raise RuntimeError(f"No price data for benchmark {cfg.benchmark}.")
    if not stock_cols:
        raise RuntimeError("None of the portfolio tickers returned price data.")

    first_valid = {t: prices[t].first_valid_index() for t in stock_cols + [cfg.benchmark]}
    first_date = prices.index[0]
    late = {t: d for t, d in first_valid.items() if d > first_date}
    late_stocks = {t: d for t, d in late.items() if t != cfg.benchmark}
    late_str = ", ".join(f"{t} (from {d.date()})" for t, d in sorted(late_stocks.items(), key=lambda x: x[1]))

    if cfg.missing_policy == "drop" and late_stocks:
        notes.append(f"Started trading after the start date: {late_str}. Dropped from the portfolio.")
        stock_cols = [t for t in stock_cols if t not in late_stocks]
        if not stock_cols:
            raise RuntimeError("Every ticker starts after the start date; choose the 'join' policy instead.")

    if cfg.missing_policy == "join":
        # Start once the benchmark and at least one stock are trading.
        new_start = max(first_valid[cfg.benchmark], min(first_valid[t] for t in stock_cols))
        joiners = [t for t in stock_cols if first_valid[t] > new_start]
        if joiners:
            notes.append("Started trading after the start date and join the portfolio on their first "
                         "trading day: " + ", ".join(f"{t} ({first_valid[t].date()})" for t in joiners) + ".")
    else:
        new_start = max(first_valid[t] for t in stock_cols + [cfg.benchmark])
        if cfg.missing_policy == "align" and late_stocks:
            notes.append(f"Started trading after the start date: {late_str}. "
                         f"Backtest start moved to {new_start.date()}.")

    if new_start > first_date and cfg.benchmark in late:
        notes.append(f"Benchmark {cfg.benchmark} data starts {first_valid[cfg.benchmark].date()}.")

    # Forward-fill gaps (holidays, halts) but never before a stock's first price.
    prices = prices.loc[new_start:, stock_cols + [cfg.benchmark]].ffill()
    prices = prices[prices[cfg.benchmark].notna()]
    if len(prices) < 2:
        raise RuntimeError("Not enough price history to run a backtest. Try an earlier start date.")
    if len(prices) < TRADING_DAYS:
        notes.append(f"Only {len(prices)} trading days of data; annualized metrics will be noisy.")
    if len(stock_cols) < MIN_STOCKS:
        notes.append(f"Portfolio now holds {len(stock_cols)} stocks (below the {MIN_STOCKS} minimum).")
    return prices


def fetch_shares_outstanding(tickers: list[str]) -> pd.Series:
    """Current shares outstanding per ticker, used for market-cap weighting."""
    shares = {}
    for t in tickers:
        value = None
        ticker = yf.Ticker(t)
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")  # newer yfinance marks fast_info deprecated
                value = ticker.fast_info.get("shares")
        except Exception:
            pass
        if not value:
            try:
                value = ticker.info.get("sharesOutstanding")
            except Exception:
                pass
        if not value:
            raise RuntimeError(
                f"Could not get shares outstanding for {t}; market-cap weighting unavailable. "
                "Use equal or custom weighting instead."
            )
        shares[t] = float(value)
    return pd.Series(shares)


# -----------------------------------------------------------------------------
# Portfolio simulation
# -----------------------------------------------------------------------------

def target_weights(cfg: Config, tickers: list[str], prices_today: pd.Series,
                   shares_out: pd.Series | None) -> pd.Series:
    if cfg.weighting == "equal":
        w = pd.Series(1.0, index=tickers)
    elif cfg.weighting == "custom":
        w = pd.Series({t: cfg.custom_weights[t] for t in tickers}, dtype=float)
    else:  # market_cap
        w = shares_out[tickers] * prices_today[tickers]
    total = w.sum()
    if total <= 0:
        raise RuntimeError("Target weights sum to zero.")
    return w / total


def rebalance_dates(index: pd.DatetimeIndex, frequency: str) -> set[pd.Timestamp]:
    """First trading day of each new period (excluding the very first day)."""
    rule = REBALANCE_RULES[frequency]
    if rule is None:
        return set()
    periods = index.to_period(rule)
    is_new = np.asarray(periods != np.roll(periods, 1))
    is_new[0] = False
    return set(index[is_new])


def simulate_portfolio(prices: pd.DataFrame, cfg: Config, tickers: list[str],
                       shares_out: pd.Series | None) -> tuple[pd.Series, int]:
    """
    Simulate daily portfolio value. Returns (value series, number of rebalances).

    A stock without a price yet (not listed) holds no shares. The portfolio
    rebalances on schedule, and also on the day a new stock starts trading.
    """
    cost_rate = cfg.cost_bps / 10_000
    px = prices[tickers]
    scheduled = rebalance_dates(px.index, cfg.rebalance)

    def rebalance(value: float, row: pd.Series, active: list[str]) -> pd.Series:
        weights = target_weights(cfg, active, row, shares_out)
        holdings = pd.Series(0.0, index=tickers)
        holdings[active] = value * weights / row[active]
        return holdings

    first = px.iloc[0]
    active = [t for t in tickers if pd.notna(first[t])]
    holdings = rebalance(cfg.initial_investment * (1 - cost_rate), first, active)

    values = np.empty(len(px))
    rebalances = 0
    for i, (day, row) in enumerate(px.iterrows()):
        priced = row.fillna(0.0)
        value = float((holdings * priced).sum())
        now_active = [t for t in tickers if pd.notna(row[t])]
        if day in scheduled or len(now_active) != len(active):
            new_holdings = rebalance(value, row, now_active)
            turnover = float(((new_holdings - holdings) * priced).abs().sum())
            value -= turnover * cost_rate
            holdings = rebalance(value, row, now_active)
            active = now_active
            rebalances += 1
        values[i] = value

    return pd.Series(values, index=px.index, name="Portfolio"), rebalances


def simulate_benchmark(prices: pd.DataFrame, cfg: Config) -> pd.Series:
    series = prices[cfg.benchmark]
    investable = cfg.initial_investment * (1 - cfg.cost_bps / 10_000)
    return (investable * series / series.iloc[0]).rename("Benchmark")


# -----------------------------------------------------------------------------
# Metrics
# -----------------------------------------------------------------------------

def daily_rf(annual_rate: float) -> float:
    return (1 + annual_rate) ** (1 / TRADING_DAYS) - 1


def compute_metrics(values: pd.Series, initial: float, rf: float) -> Metrics:
    returns = values.pct_change().dropna()
    final = float(values.iloc[-1])
    total_return = final / initial - 1

    years = (values.index[-1] - values.index[0]).days / 365.25
    cagr = (final / initial) ** (1 / years) - 1 if years > 0 and final > 0 else float("nan")

    excess = returns - daily_rf(rf)
    std = excess.std(ddof=1)
    sharpe = float(excess.mean() / std * np.sqrt(TRADING_DAYS)) if std > 0 else float("nan")
    volatility = float(returns.std(ddof=1) * np.sqrt(TRADING_DAYS))

    max_dd = float(drawdown_series(values).min())
    return Metrics(final, total_return, cagr, volatility, sharpe, max_dd)


def drawdown_series(values: pd.Series) -> pd.Series:
    return values / values.cummax() - 1


def alpha_beta(portfolio: pd.Series, benchmark: pd.Series, rf: float) -> tuple[float, float]:
    """Jensen's alpha (annualized) and beta from daily excess returns."""
    r_p = portfolio.pct_change().dropna() - daily_rf(rf)
    r_b = benchmark.pct_change().dropna() - daily_rf(rf)
    r_p, r_b = r_p.align(r_b, join="inner")
    if len(r_b) < 2:
        return float("nan"), float("nan")
    var_b = r_b.var(ddof=1)
    if var_b == 0:
        return float("nan"), float("nan")
    beta = float(r_p.cov(r_b) / var_b)
    daily_alpha = r_p.mean() - beta * r_b.mean()
    alpha = float((1 + daily_alpha) ** TRADING_DAYS - 1)
    return alpha, beta


# -----------------------------------------------------------------------------
# Investment grade
# -----------------------------------------------------------------------------

GRADE_RULES = [
    # (label, thresholds for 1 / 2 / 3 points)
    ("Sharpe ratio", (0.5, 1.0, 1.5)),
    ("Alpha", (-0.02, 0.0, 0.05)),
    ("CAGR vs. benchmark", (-0.02, 0.0, 0.03)),
    ("Max drawdown", (-0.50, -0.35, -0.20)),
]


def _score(value: float, thresholds: tuple[float, float, float]) -> int:
    """0-3 points: one point for each threshold the value meets or beats."""
    if np.isnan(value):
        return 0
    return sum(value >= t for t in thresholds)


def investment_grade(port: Metrics, bench: Metrics, alpha: float) -> tuple[str, list[tuple[str, int]]]:
    """
    Score four dimensions 0-3 each (max 12):
      Risk-adjusted return  Sharpe ratio             >= 0.5 / 1.0 / 1.5
      Skill vs. benchmark   Alpha                    >= -2% / 0% / +5%
      Relative growth       CAGR minus bench CAGR    >= -2% / 0% / +3%
      Downside protection   Max drawdown             >= -50% / -35% / -20%
    Grade: 10-12 Excellent, 7-9 Good, 4-6 Average, 0-3 Poor.
    """
    values = [port.sharpe, alpha, port.cagr - bench.cagr, port.max_drawdown]
    breakdown = [(label, _score(v, th)) for (label, th), v in zip(GRADE_RULES, values)]
    total = sum(points for _, points in breakdown)
    if total >= 10:
        grade = "Excellent"
    elif total >= 7:
        grade = "Good"
    elif total >= 4:
        grade = "Average"
    else:
        grade = "Poor"
    return grade, breakdown


# -----------------------------------------------------------------------------
# Backtest
# -----------------------------------------------------------------------------

def run_backtest(cfg: Config, notes: list[str] | None = None,
                 prices: pd.DataFrame | None = None) -> BacktestResult:
    """
    Run a full backtest. `prices` may be passed in (adjusted closes for the
    tickers and benchmark) to skip the download, e.g. when cached.
    """
    notes = list(notes or [])
    if prices is None:
        prices = download_prices(cfg.tickers + [cfg.benchmark], cfg.start, cfg.end)
    prices = clean_prices(prices, cfg, notes)
    tickers = [c for c in prices.columns if c != cfg.benchmark]

    shares_out = fetch_shares_outstanding(tickers) if cfg.weighting == "market_cap" else None

    first = prices[tickers].iloc[0]
    first_active = [t for t in tickers if pd.notna(first[t])]
    start_weights = target_weights(cfg, first_active, first, shares_out)
    joined = {t: prices[t].first_valid_index() for t in tickers if t not in first_active}

    port_values, rebalances = simulate_portfolio(prices, cfg, tickers, shares_out)
    bench_values = simulate_benchmark(prices, cfg)

    port = compute_metrics(port_values, cfg.initial_investment, cfg.risk_free_rate)
    bench = compute_metrics(bench_values, cfg.initial_investment, cfg.risk_free_rate)
    alpha, beta = alpha_beta(port_values, bench_values, cfg.risk_free_rate)
    grade, breakdown = investment_grade(port, bench, alpha)

    return BacktestResult(
        config=cfg,
        tickers=tickers,
        start_weights=start_weights,
        joined=joined,
        portfolio_values=port_values,
        benchmark_values=bench_values,
        portfolio=port,
        benchmark=bench,
        alpha=alpha,
        beta=beta,
        outperformance=port.total_return - bench.total_return,
        rebalances=rebalances,
        grade=grade,
        grade_breakdown=breakdown,
        warnings=notes,
    )


# -----------------------------------------------------------------------------
# Terminal report
# -----------------------------------------------------------------------------

def money(x: float) -> str:
    return f"${x:,.2f}"


def pct(x: float, signed: bool = False) -> str:
    if np.isnan(x):
        return "n/a"
    return f"{x:+.2%}" if signed else f"{x:.2%}"


def num(x: float) -> str:
    return "n/a" if np.isnan(x) else f"{x:.2f}"


def summary_rows(r: BacktestResult) -> list[tuple[str, str]]:
    """The headline metrics, in display order."""
    return [
        ("Initial Investment", money(r.config.initial_investment)),
        ("Final Portfolio Value", money(r.portfolio.final_value)),
        ("Benchmark Final Value", money(r.benchmark.final_value)),
        ("Total Return %", pct(r.portfolio.total_return)),
        ("CAGR", pct(r.portfolio.cagr)),
        ("Sharpe Ratio", num(r.portfolio.sharpe)),
        ("Max Drawdown", pct(r.portfolio.max_drawdown)),
        ("Alpha (annualized)", pct(r.alpha, signed=True)),
        ("Beta", num(r.beta)),
        ("Outperformance %", pct(r.outperformance, signed=True)),
        ("Investment Grade", r.grade.upper()),
    ]


def comparison_rows(r: BacktestResult) -> list[tuple[str, str, str]]:
    p, b = r.portfolio, r.benchmark
    return [
        ("Final Value", money(p.final_value), money(b.final_value)),
        ("Total Return", pct(p.total_return), pct(b.total_return)),
        ("CAGR", pct(p.cagr), pct(b.cagr)),
        ("Volatility (annualized)", pct(p.volatility), pct(b.volatility)),
        ("Sharpe Ratio", num(p.sharpe), num(b.sharpe)),
        ("Max Drawdown", pct(p.max_drawdown), pct(b.max_drawdown)),
    ]


def print_report(r: BacktestResult) -> None:
    cfg = r.config
    line = "=" * 64
    sub = "-" * 64
    idx = r.portfolio_values.index

    for note in r.warnings:
        print(f"  [WARNING] {note}")

    print(f"\n{line}\n{'PORTFOLIO BACKTEST REPORT':^64}\n{line}")
    print(f"  Period            : {idx[0].date()} to {idx[-1].date()} "
          f"({r.years:.1f} years, {len(idx)} trading days)")
    print(f"  Benchmark         : {cfg.benchmark}")
    print(f"  Weighting         : {cfg.weighting.replace('_', ' ').title()}")
    print(f"  Rebalancing       : {cfg.rebalance.title()} ({r.rebalances} rebalances)")
    print(f"  Risk-free rate    : {cfg.risk_free_rate:.2%}")
    if cfg.cost_bps:
        print(f"  Transaction cost  : {cfg.cost_bps:g} bps")

    print(f"\n  Starting allocation ({len(r.start_weights)} stocks):")
    for t, w in r.start_weights.sort_values(ascending=False).items():
        print(f"    {t:<8}{w:>8.2%}")
    for t, d in sorted(r.joined.items(), key=lambda x: x[1]):
        print(f"    {t:<8}{'joins ' + str(d.date()):>18}")

    print(f"\n{sub}\n  {'RESULTS':<30}\n{sub}")
    for label, value in summary_rows(r):
        print(f"  {label:<30}{value:>20}")

    print(f"\n{sub}\n  {'PORTFOLIO vs. BENCHMARK':<30}{'Portfolio':>15}{cfg.benchmark:>15}\n{sub}")
    for label, p, b in comparison_rows(r):
        print(f"  {label:<30}{p:>15}{b:>15}")

    print(f"\n{sub}\n  INVESTMENT GRADE BREAKDOWN (0-3 points each)\n{sub}")
    for label, points in r.grade_breakdown:
        print(f"  {label:<30}{'#' * points:<4}{points}/3")
    total = sum(p for _, p in r.grade_breakdown)
    print(f"  {'Total':<30}{'':<4}{total}/12  ->  {r.grade}")
    print("  Scale: 10-12 Excellent | 7-9 Good | 4-6 Average | 0-3 Poor")
    print(f"{line}\n")


def main() -> None:
    cfg, notes = config_from_inputs()
    print(f"Downloading prices for {len(cfg.tickers)} stocks + {cfg.benchmark} "
          f"({cfg.start} to {cfg.end})...")
    print_report(run_backtest(cfg, notes))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError) as exc:
        sys.exit(f"\nError: {exc}")

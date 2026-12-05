# Portfolio Analysis & Backtesting Model

A single Python script (`portfolio_backtest.py`) that builds a 10-20 stock portfolio,
backtests it against a benchmark (QQQ by default), and reports performance and risk metrics.

## Quick start

```bash
pip install -r requirements.txt
python portfolio_backtest.py
```

Edit the **CUSTOM PORTFOLIO INPUTS** section at the top of the script:

| Input | Options |
|---|---|
| `TICKERS` | 10-20 stock symbols |
| `BENCHMARK` | Default `QQQ` (use `SPY` for broad market) |
| `START_DATE` / `END_DATE` | `YYYY-MM-DD` (`END_DATE = None` → today) |
| `INITIAL_INVESTMENT` | Starting capital in dollars |
| `WEIGHTING_METHOD` | `equal`, `market_cap`, `custom` (+ `CUSTOM_WEIGHTS`) |
| `REBALANCE_FREQUENCY` | `none`, `monthly`, `quarterly`, `yearly` |
| `RISK_FREE_RATE` | Annual rate as a decimal (`0.04` = 4%) |
| `TRANSACTION_COST_BPS` | Optional trading cost per rebalance |
| `MISSING_DATA_POLICY` | `align` (shift start date) or `drop` (remove late-listed tickers) |

## Output

Initial investment, final portfolio value, benchmark final value, total return %, CAGR,
Sharpe ratio, max drawdown, alpha, beta, outperformance %, and an investment grade
(Excellent / Good / Average / Poor), plus a side-by-side comparison with the benchmark
and a breakdown of how the grade was scored.

## Methodology

- Split- and dividend-adjusted prices from Yahoo Finance (total return).
- Share-count simulation: weights drift between rebalances and reset on the first
  trading day of each new month / quarter / year.
- Sharpe and beta from daily returns, annualized with 252 trading days.
- Alpha is Jensen's alpha (annualized regression intercept on excess returns).
- Outperformance = portfolio total return − benchmark total return (percentage points).
- Market-cap weights use *current* shares outstanding × price on each rebalance date
  (historical share counts aren't available from Yahoo).
- Investment grade scores Sharpe, alpha, CAGR vs. benchmark and max drawdown 0-3 points
  each: 10-12 Excellent, 7-9 Good, 4-6 Average, 0-3 Poor.

---

# DCF Valuation Website

A static website (`docs/`) that presents three discounted cash flow valuations
(AltaGas, Keyera and Nebius): football-field summary, forecast charts, the
EV-to-equity bridge, WACC build, sensitivity heat maps, scenarios, risks, the
full three-statement model and sources.

| Path | What it is |
|---|---|
| `dcf-models/` | Source files: `<Name>_DCF_Model.xlsx` and optional `<Name>_DCF_Summary.docx` |
| `tools/build_dcf_site.py` | Reads the models and summaries and writes `docs/data/*.js` |
| `docs/` | The website (`index.html`, `assets/`, generated `data/`, downloadable `files/`) |

## Update or add a valuation

```bash
pip install openpyxl python-docx
python tools/build_dcf_site.py
```

Drop a new `<Name>_DCF_Model.xlsx` (same tab layout: Cover, Dashboard, DCF,
WACC, Sensitivity, Scenarios, Sources, ...) into `dcf-models/` and re-run the
script; it appears on the site automatically. Save workbooks in Excel before
running so cached formula values are current.

## View or publish

Open `docs/index.html` in a browser, no server needed. To publish free on
GitHub Pages: repository Settings → Pages → Deploy from a branch → select the
branch and the `/docs` folder.

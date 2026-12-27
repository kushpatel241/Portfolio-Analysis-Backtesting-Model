# Portfolio Analysis & Backtesting Model

Build a 10-20 stock portfolio, backtest it against a benchmark (QQQ by default), and see
total return, CAGR, Sharpe ratio, max drawdown, alpha, beta, outperformance and an
investment grade (Excellent / Good / Average / Poor).

It comes in two forms that share the same engine:

| File | What it is |
|---|---|
| `app.py` | **Website**: form on the left, metrics and interactive charts on the right |
| `portfolio_backtest.py` | Engine + terminal version that prints a text report |

---

## Run it on your computer

### 1. Install Python (one time)

Download Python 3.10 or newer from <https://www.python.org/downloads/>.
**Windows:** on the first installer screen, tick **"Add python.exe to PATH"**.

### 2. Download this project

On the GitHub page click the green **Code** button → **Download ZIP**, then unzip it.
(Or with Git: `git clone https://github.com/kushpatel241/Portfolio-Analysis-Backtesting-Model.git`)

### 3. Start the website

**Easiest:** double-click the launcher in the project folder:

- **Windows:** `run_app.bat`
- **Mac:** `run_app.command` (first time: right-click → **Open** → **Open**, because macOS blocks
  downloaded scripts)

**Or from a terminal** (Terminal on Mac, Command Prompt on Windows), inside the project folder:

```bash
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

(On Mac use `python3` instead of `python`.)

Your browser opens at <http://localhost:8501>. Set your portfolio in the sidebar and press
**Run backtest**. To stop the app, close the terminal window or press `Ctrl+C` in it.

### Terminal-only version

Edit the **CUSTOM PORTFOLIO INPUTS** section at the top of `portfolio_backtest.py`, then:

```bash
python portfolio_backtest.py
```

Run these commands in a terminal, **not** inside the Python `>>>` prompt or IDLE's shell.

---

## Put it online (free)

Streamlit Community Cloud hosts the app from this GitHub repo at a public URL:

1. Go to <https://share.streamlit.io> and sign in with GitHub.
2. Click **Create app** → **Deploy a public app from GitHub**.
3. Repository: `kushpatel241/Portfolio-Analysis-Backtesting-Model`, branch:
   `claude/stock-portfolio-backtest-ngomf1` (or `main` once merged), main file: `app.py`.
4. Optionally pick a custom URL like `my-backtester.streamlit.app`, then click **Deploy**.

Every push to that branch updates the live site automatically.

---

## Inputs

| Input | Options |
|---|---|
| Tickers | 10-20 stock symbols |
| Benchmark | Default `QQQ` (use `SPY` for the broad market) |
| Start / end date | Any range Yahoo Finance has data for |
| Initial investment | Starting capital in dollars |
| Weighting | Equal, market cap, or custom weights |
| Rebalancing | None, monthly, quarterly, yearly |
| Risk-free rate | Annual rate, e.g. 4% |
| Transaction cost | Optional cost per trade, in basis points |
| Late-listed stocks | **Join** on first trading day (default), **move** the start date forward, or **drop** them |

## Methodology

- Split- and dividend-adjusted prices from Yahoo Finance (total return).
- Share-count simulation: weights drift between rebalances and reset on the first trading
  day of each new month / quarter / year. A stock that lists after the start date is bought
  on its first trading day (the portfolio rebalances to include it).
- Sharpe and beta from daily returns, annualized with 252 trading days.
- Alpha is Jensen's alpha (annualized regression intercept on excess returns).
- Outperformance = portfolio total return − benchmark total return (percentage points).
- Market-cap weights use *current* shares outstanding × price on each rebalance date
  (historical share counts aren't available from Yahoo).
- Investment grade scores Sharpe, alpha, CAGR vs. benchmark and max drawdown 0-3 points each:
  10-12 Excellent, 7-9 Good, 4-6 Average, 0-3 Poor.

For education only. Past performance does not predict future results.

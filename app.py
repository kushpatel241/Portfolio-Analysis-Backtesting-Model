"""
Portfolio Backtester - website version.

Run locally:   streamlit run app.py
Deploy free:   share.streamlit.io -> New app -> pick this repo -> app.py
"""

from __future__ import annotations

from datetime import date

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import portfolio_backtest as pb

# Validated categorical slots 1 and 2 (blue / orange).
PORTFOLIO_COLOR = "#257de0"
BENCHMARK_COLOR = "#f47230"

GRADE_STYLE = {
    "Excellent": ("🟢", "success"),
    "Good": ("🔵", "info"),
    "Average": ("🟡", "warning"),
    "Poor": ("🔴", "error"),
}

WEIGHTING_LABELS = {"Equal weight": "equal", "Market cap weight": "market_cap", "Custom weights": "custom"}
REBALANCE_LABELS = {"None": "none", "Monthly": "monthly", "Quarterly": "quarterly", "Yearly": "yearly"}
POLICY_LABELS = {
    "Join on first trading day": "join",
    "Move start date forward": "align",
    "Drop late tickers": "drop",
}

st.set_page_config(page_title="Portfolio Backtester", page_icon="📈", layout="wide")


@st.cache_data(ttl=3600, show_spinner=False)
def cached_prices(tickers: tuple[str, ...], start: date, end: date) -> pd.DataFrame:
    return pb.download_prices(list(tickers), start, end)


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def cached_shares(tickers: tuple[str, ...]) -> pd.Series:
    return pb.fetch_shares_outstanding(list(tickers))


# Market-cap weighting fetches shares outstanding; route it through the cache.
pb.fetch_shares_outstanding = lambda tickers: cached_shares(tuple(tickers))


def dollars(x: float) -> str:
    return f"${x:,.0f}"


def signed_dollars(x: float) -> str:
    return f"{'-' if x < 0 else '+'}${abs(x):,.0f}"


def parse_tickers(text: str) -> list[str]:
    parts = text.replace("\n", ",").replace(" ", ",").split(",")
    return list(dict.fromkeys(p.strip().upper().strip("\"'") for p in parts if p.strip().strip("\"'")))


# -----------------------------------------------------------------------------
# Sidebar: inputs
# -----------------------------------------------------------------------------

with st.sidebar:
    st.header("Portfolio inputs")
    tickers_text = st.text_area(
        "Tickers (10-20, comma separated)",
        value=", ".join(pb.TICKERS),
        height=110,
    )
    tickers = parse_tickers(tickers_text)
    st.caption(f"{len(tickers)} tickers")

    benchmark = st.text_input("Benchmark", value=pb.BENCHMARK).strip().upper()

    start = st.date_input("Start date", value=date.fromisoformat(pb.START_DATE),
                          min_value=date(1990, 1, 1), max_value=date.today())
    end = st.date_input("End date", value=date.today(),
                        min_value=date(1990, 1, 1), max_value=date.today())

    initial = st.number_input("Initial investment ($)", min_value=100.0,
                              value=float(pb.INITIAL_INVESTMENT), step=1000.0, format="%.2f")

    weighting_label = st.selectbox("Weighting method", list(WEIGHTING_LABELS))
    weighting = WEIGHTING_LABELS[weighting_label]

    custom_weights: dict[str, float] = {}
    if weighting == "custom":
        defaults = {t: float(pb.CUSTOM_WEIGHTS.get(t, 0.0)) for t in tickers}
        if sum(defaults.values()) == 0:
            defaults = {t: round(100 / len(tickers), 2) for t in tickers}
        edited = st.data_editor(
            pd.DataFrame({"Ticker": list(defaults), "Weight": list(defaults.values())}),
            hide_index=True,
            disabled=["Ticker"],
            column_config={"Weight": st.column_config.NumberColumn(min_value=0.0, step=0.5)},
            key=f"weights-{','.join(tickers)}",
        )
        custom_weights = dict(zip(edited["Ticker"], edited["Weight"].fillna(0.0)))
        st.caption(f"Total: {sum(custom_weights.values()):g} (normalized to 100%)")

    rebalance = REBALANCE_LABELS[st.selectbox("Rebalancing", list(REBALANCE_LABELS), index=2)]
    rf_pct = st.number_input("Risk-free rate (%)", min_value=-5.0, max_value=25.0,
                             value=pb.RISK_FREE_RATE * 100, step=0.25)

    with st.expander("Advanced"):
        cost_bps = st.number_input("Transaction cost (bps per trade)", min_value=0.0,
                                   value=float(pb.TRANSACTION_COST_BPS), step=1.0)
        policy = POLICY_LABELS[st.selectbox(
            "Stocks that listed after the start date", list(POLICY_LABELS),
            help="Join: buy each stock on its first trading day. "
                 "Move: start the backtest once every stock trades. "
                 "Drop: leave those stocks out.",
        )]

    run = st.button("Run backtest", type="primary", width="stretch")


# -----------------------------------------------------------------------------
# Main: results
# -----------------------------------------------------------------------------

st.title("📈 Portfolio Backtester")
st.caption("Backtest a stock portfolio against a benchmark using adjusted prices from Yahoo Finance.")

if run:
    st.session_state["params"] = dict(
        tickers=tickers, benchmark=benchmark, start=start, end=end,
        initial_investment=initial, weighting=weighting, custom_weights=custom_weights,
        rebalance=rebalance, risk_free_rate=rf_pct / 100, cost_bps=cost_bps, missing_policy=policy,
    )

params = st.session_state.get("params")
if params is None:
    st.info("Set your portfolio in the sidebar (tap **»** at the top left on a phone) and press **Run backtest**.")
    st.stop()

try:
    cfg, notes = pb.make_config(**params)
    with st.spinner("Downloading prices and running the backtest..."):
        prices = cached_prices(tuple(cfg.tickers + [cfg.benchmark]), cfg.start, cfg.end)
        result = pb.run_backtest(cfg, notes, prices=prices.copy())
except (ValueError, RuntimeError) as exc:
    st.error(str(exc))
    st.stop()

for note in result.warnings:
    st.warning(note)

idx = result.portfolio_values.index
icon, kind = GRADE_STYLE[result.grade]
score = sum(p for _, p in result.grade_breakdown)
getattr(st, kind)(
    f"**Investment grade: {result.grade}** ({score}/12)  ·  "
    f"{idx[0].date()} to {idx[-1].date()} ({result.years:.1f} years)  ·  "
    f"vs. {cfg.benchmark}",
    icon=icon,
)

# Headline metrics
p, b = result.portfolio, result.benchmark
row1 = st.columns(5)
row1[0].metric("Initial investment", dollars(cfg.initial_investment))
row1[1].metric("Final portfolio value", dollars(p.final_value),
               signed_dollars(p.final_value - cfg.initial_investment))
row1[2].metric(f"Benchmark final value ({cfg.benchmark})", dollars(b.final_value),
               signed_dollars(b.final_value - cfg.initial_investment))
row1[3].metric("Total return", pb.pct(p.total_return))
row1[4].metric("Outperformance", pb.pct(result.outperformance, signed=True),
               help="Portfolio total return minus benchmark total return.")

row2 = st.columns(5)
row2[0].metric("CAGR", pb.pct(p.cagr), help="Compound annual growth rate.")
row2[1].metric("Sharpe ratio", pb.num(p.sharpe),
               help="Annualized excess return per unit of volatility.")
row2[2].metric("Max drawdown", pb.pct(p.max_drawdown), help="Largest peak-to-trough fall.")
row2[3].metric("Alpha (annualized)", pb.pct(result.alpha, signed=True),
               help="Jensen's alpha: return beyond what beta to the benchmark explains.")
row2[4].metric("Beta", pb.num(result.beta), help="Sensitivity to benchmark moves (1.0 = same).")


def line_chart(series: dict[str, tuple[pd.Series, str]], y_title: str, tickformat: str,
               hoverformat: str) -> go.Figure:
    fig = go.Figure()
    for name, (s, color) in series.items():
        fig.add_trace(go.Scatter(
            x=s.index, y=s.values, name=name, mode="lines",
            line=dict(color=color, width=2),
            hovertemplate=f"%{{y:{hoverformat}}}<extra>{name}</extra>",
        ))
    fig.update_layout(
        height=380, margin=dict(l=10, r=10, t=10, b=10), hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
        yaxis=dict(title=y_title, tickformat=tickformat),
    )
    return fig


tab_growth, tab_dd, tab_details = st.tabs(["Growth", "Drawdown", "Details"])

with tab_growth:
    st.plotly_chart(line_chart(
        {"Portfolio": (result.portfolio_values, PORTFOLIO_COLOR),
         cfg.benchmark: (result.benchmark_values, BENCHMARK_COLOR)},
        "Value ($)", "$,.0f", "$,.2f",
    ), width="stretch")

with tab_dd:
    st.plotly_chart(line_chart(
        {"Portfolio": (pb.drawdown_series(result.portfolio_values), PORTFOLIO_COLOR),
         cfg.benchmark: (pb.drawdown_series(result.benchmark_values), BENCHMARK_COLOR)},
        "Drawdown from peak", ".0%", ".1%",
    ), width="stretch")

with tab_details:
    left, right = st.columns(2)
    with left:
        st.subheader("Portfolio vs. benchmark")
        st.dataframe(
            pd.DataFrame(pb.comparison_rows(result), columns=["Metric", "Portfolio", cfg.benchmark]),
            hide_index=True, width="stretch",
        )
        st.subheader("Investment grade breakdown")
        thresholds = {label: th for label, th in pb.GRADE_RULES}
        st.dataframe(
            pd.DataFrame(
                [(label, f"{pts}/3", " / ".join(
                    pb.num(t) if label == "Sharpe ratio" else pb.pct(t) for t in thresholds[label]))
                 for label, pts in result.grade_breakdown],
                columns=["Dimension", "Points", "Thresholds for 1 / 2 / 3 pts"],
            ),
            hide_index=True, width="stretch",
        )
        st.caption("10-12 Excellent · 7-9 Good · 4-6 Average · 0-3 Poor")
    with right:
        st.subheader("Starting allocation")
        alloc = pd.DataFrame({
            "Ticker": result.start_weights.index,
            "Weight": result.start_weights.map(lambda w: f"{w:.2%}").values,
            "Note": "",
        })
        joined = pd.DataFrame({
            "Ticker": list(result.joined),
            "Weight": "-",
            "Note": [f"joins {d.date()}" for d in result.joined.values()],
        })
        st.dataframe(pd.concat([alloc, joined], ignore_index=True),
                     hide_index=True, width="stretch")
        st.caption(f"Rebalancing: {cfg.rebalance} ({result.rebalances} rebalances)")

    daily = pd.DataFrame({"Portfolio": result.portfolio_values,
                          cfg.benchmark: result.benchmark_values}).round(2)
    st.download_button("Download daily values (CSV)", daily.to_csv().encode(),
                       file_name="backtest_values.csv", mime="text/csv")

st.caption("For education only - past performance does not predict future results.")

#!/bin/bash
# Double-click to install requirements and open the Portfolio Backtester in your browser (Mac).
cd "$(dirname "$0")"
python3 -m pip install -r requirements.txt
python3 -m streamlit run app.py

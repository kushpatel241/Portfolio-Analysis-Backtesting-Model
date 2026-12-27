@echo off
REM Double-click to install requirements and open the Portfolio Backtester in your browser (Windows).
cd /d "%~dp0"
python -m pip install -r requirements.txt
python -m streamlit run app.py
pause

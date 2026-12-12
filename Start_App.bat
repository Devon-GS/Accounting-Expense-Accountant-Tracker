@echo off
cd /d "%~dp0"
echo Starting Personal Accounting App...
echo Keep this window open while using the app. Close it when you are done.
echo.

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m streamlit run app.py
) else if exist "venv\Scripts\python.exe" (
    "venv\Scripts\python.exe" -m streamlit run app.py
) else (
    python -m streamlit run app.py
)

pause
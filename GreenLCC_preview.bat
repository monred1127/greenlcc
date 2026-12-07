@echo off
rem headless launcher (used for automated testing / preview)
cd /d "%~dp0app"
"%~dp0.venv\Scripts\python.exe" -m streamlit run app.py --server.port 8501 --server.headless true

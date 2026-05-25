@echo off
setlocal
cd /d "%~dp0"
py -m streamlit run app.py --server.port 8600
endlocal
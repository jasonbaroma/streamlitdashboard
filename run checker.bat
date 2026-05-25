@echo off
setlocal
cd /d "%~dp0"

set "INPUT=domains.xlsx"

if not exist "%INPUT%" (
  echo ERROR: "%INPUT%" not found in this folder:
  echo %cd%
  echo.
  echo Put your domains.xlsx in this same folder and try again.
  pause
  exit /b 1
)

where py >nul 2>nul
if %errorlevel%==0 (
  py domain_checker.py "%INPUT%"
) else (
  python domain_checker.py "%INPUT%"
)

echo.
echo Done. Check the Output folder for the latest DomainCheck_YYYYMMDD_HHMMSS results.
pause
endlocal

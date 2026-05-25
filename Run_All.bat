@echo off
setlocal EnableExtensions
cd /d "%~dp0"

REM --- Start Streamlit dashboard in a new window (keeps running) ---
start "Domain Dashboard" /min cmd /c py -m streamlit run app.py --server.port 8600

REM Optional: open the dashboard in your browser
timeout /t 2 /nobreak >nul
start "" "http://localhost:8600"

REM --- Validate input file for checker ---
set "INPUT=domains.xlsx"
if not exist "%INPUT%" (
  echo ERROR: "%INPUT%" not found in this folder:
  echo %cd%
  echo.
  echo Put your domains.xlsx in this same folder and try again.
  pause
  exit /b 1
)

:WAIT_FOR_1PM
REM PowerShell calculates the next 1:00 PM and how many seconds until then
for /f "usebackq delims=" %%A in (`powershell -NoProfile -Command ^
  "$now=Get-Date; " ^
  "$target=Get-Date -Hour 13 -Minute 0 -Second 0; " ^
  "if($now -ge $target){$target=$target.AddDays(1)}; " ^
  "$secs=[int]([math]::Ceiling(($target-$now).TotalSeconds)); " ^
  "Write-Output ($target.ToString('yyyy-MM-dd HH:mm:ss') + '|' + $secs)" ^
`) do set "NEXT=%%A"

for /f "tokens=1,2 delims=|" %%T in ("%NEXT%") do (
  set "TARGET=%%T"
  set "SECS=%%U"
)

echo.
echo Current time: %date% %time%
echo Next run at:  %TARGET%
echo Waiting %SECS% seconds...

powershell -NoProfile -Command "Start-Sleep -Seconds %SECS%"

echo.
echo Running domain checker now... (%date% %time%)

where py >nul 2>nul
if %errorlevel%==0 (
  py domain_checker.py "%INPUT%"
) else (
  python domain_checker.py "%INPUT%"
)

echo Run complete. Next run will be at 1:00 PM again.
goto WAIT_FOR_1PM
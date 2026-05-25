@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"

set "INPUT=domains.xlsx"

if not exist "%INPUT%" (
  echo ERROR: "%INPUT%" not found in this folder:
  echo %cd%
  exit /b 1
)

:LOOP
rem Build today's 1 PM timestamp using WMIC (locale-safe)
for /f "skip=1 tokens=1 delims=" %%A in ('wmic os get LocalDateTime ^| findstr /r "[0-9]"') do set "LDT=%%A"
set "YYYY=!LDT:~0,4!"
set "MM=!LDT:~4,2!"
set "DD=!LDT:~6,2!"
set "TODAY=!YYYY!!MM!!DD!"
set "NOW_HH=!LDT:~8,2!"
set "NOW_MI=!LDT:~10,2!"
set "NOW_SS=!LDT:~12,2!"

rem Decide whether next run is today 13:00 or tomorrow 13:00
set "RUNDATE=!TODAY!"
if !NOW_HH!!NOW_MI! GEQ 1300 (
  rem Tomorrow
  for /f %%D in ('powershell -NoProfile -Command "(Get-Date).AddDays(1).ToString('yyyyMMdd')"') do set "RUNDATE=%%D"
)

echo.
echo Current time: !YYYY!-!MM!-!DD! !NOW_HH!:!NOW_MI!:!NOW_SS!
echo Next run at:  !RUNDATE:~0,4!-!RUNDATE:~4,2!-!RUNDATE:~6,2! 13:00:00
echo Waiting...

rem Wait until next run time (PowerShell sleep-until)
powershell -NoProfile -Command ^
  "$target = [datetime]::ParseExact('%RUNDATE%130000','yyyyMMddHHmmss',$null); " ^
  "if($target -lt (Get-Date)){$target = $target.AddDays(1)}; " ^
  "Start-Sleep -Seconds ([int]($target - (Get-Date)).TotalSeconds)"

echo.
echo Running domain checker now... (%date% %time%)

where py >nul 2>nul
if %errorlevel%==0 (
  py domain_checker.py "%INPUT%"
) else (
  python domain_checker.py "%INPUT%"
)

echo Run complete. Looping for next day...
goto LOOP
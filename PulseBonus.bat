@echo off
cd /d "%~dp0"
where pythonw >nul 2>&1
if %errorlevel%==0 (
  start "" pythonw "PulseBonus.pyw"
) else (
  start "" python "PulseBonus.pyw"
)

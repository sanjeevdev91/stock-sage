@echo off
rem Start Stock Sage in the background (website + monitor + Telegram alerts).
rem Works from any folder: double-click it, or type .\start in a terminal here.
pushd "%~dp0"
if not exist "venv\Scripts\python.exe" (
  echo Stock Sage is not set up yet. In this folder run:
  echo   python -m venv venv
  echo   venv\Scripts\pip install -r requirements.txt
  popd
  exit /b 1
)
"venv\Scripts\python.exe" -m stocksage start %*
set CODE=%ERRORLEVEL%
popd
exit /b %CODE%

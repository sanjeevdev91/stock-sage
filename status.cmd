@echo off
rem Show whether Stock Sage is running, its last monitor round and alerts today.
rem Works from any folder: double-click it, or type .\status in a terminal here.
pushd "%~dp0"
if not exist "venv\Scripts\python.exe" (
  echo Stock Sage is not set up yet. In this folder run:
  echo   python -m venv venv
  echo   venv\Scripts\pip install -r requirements.txt
  popd
  exit /b 1
)
"venv\Scripts\python.exe" -m stocksage status %*
set CODE=%ERRORLEVEL%
popd
exit /b %CODE%

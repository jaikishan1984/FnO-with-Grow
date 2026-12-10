@echo off
REM Nifty Options Desk on Windows: double-click this file (or type run.bat). Opens http://localhost:8000
REM Needs Python 3.10+ (python.org, tick "Add python.exe to PATH") and Git.
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist .venv\Scripts\python.exe (
  echo First run: setting up Python packages, about a minute...
  py -3 -m venv .venv 2>nul || python -m venv .venv
  .venv\Scripts\python -m pip install -q --upgrade pip
  .venv\Scripts\python -m pip install -q -r requirements.txt || .venv\Scripts\python -m pip install -q fastapi uvicorn httpx pyyaml
)
start "" cmd /c "timeout /t 6 >nul & start http://localhost:8000"
echo Desk running at http://localhost:8000  (close this window or press Ctrl+C to stop)
.venv\Scripts\python -m uvicorn app.gateway:app --host 127.0.0.1 --port 8000
pause

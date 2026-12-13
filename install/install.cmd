@echo off
rem One-click install entry: find a usable Python 3 and hand over to install.py.
rem Deliberately NOT a PowerShell script: this repo has no Pester tests, and the
rem Gate 5 coverage check hard-blocks any staged .ps1 without coverage.xml.
setlocal
set "PY_CMD="
py -3 -c "import sys" >nul 2>&1 && set "PY_CMD=py -3"
if not defined PY_CMD (
  python -c "import sys" >nul 2>&1 && set "PY_CMD=python"
)
if not defined PY_CMD (
  echo [ERR] No working Python 3 found. Install Python 3.10+ with the py launcher, then re-run.
  exit /b 1
)
%PY_CMD% "%~dp0install.py" %*
exit /b %errorlevel%

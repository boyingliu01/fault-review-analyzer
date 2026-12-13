@echo off
rem One-click uninstall entry: same interpreter discovery as install.cmd.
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
%PY_CMD% "%~dp0install.py" uninstall %*
exit /b %errorlevel%

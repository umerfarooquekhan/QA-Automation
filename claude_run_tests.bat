@echo off
rem Helper made by Claude: installs API deps and runs the API tests. Output goes to data\claude_logs\test_run.log
cd /d "%~dp0"
if not exist data\claude_logs mkdir data\claude_logs
set LOG=data\claude_logs\test_run.log
echo === START %DATE% %TIME% === > %LOG%
".venv\Scripts\python.exe" --version >> %LOG% 2>&1
echo === pip install === >> %LOG%
".venv\Scripts\python.exe" -m pip install -q -r requirements-api.txt >> %LOG% 2>&1
echo PIP_EXIT=%ERRORLEVEL% >> %LOG%
echo === pytest === >> %LOG%
".venv\Scripts\python.exe" -m pytest -rs >> %LOG% 2>&1
echo PYTEST_EXIT=%ERRORLEVEL% >> %LOG%
echo === DONE === >> %LOG%

@echo off
rem Helper made by Claude: starts demo site, worker and API in the background. Logs: data\claude_logs\
cd /d "%~dp0"
if not exist data\claude_logs mkdir data\claude_logs
set PY=.venv\Scripts\python.exe
echo stack %DATE% %TIME%> data\claude_logs\stack.log
findstr /r /b /c:"APP_SECRET_KEY=..*" .env >nul
if not errorlevel 1 goto haskey
echo.>> .env
for /f %%k in ('%PY% -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"') do echo APP_SECRET_KEY=%%k>> .env
echo added APP_SECRET_KEY to .env>> data\claude_logs\stack.log
:haskey
start "QA demo site" /min cmd /c "%PY% -u scripts\demo_site.py > data\claude_logs\demo_site.log 2>&1"
start "QA worker" /min cmd /c "%PY% -u -m api.worker > data\claude_logs\worker.log 2>&1"
start "QA API" /min cmd /c "%PY% -u -m uvicorn api.main:app --port 8001 > data\claude_logs\api.log 2>&1"
echo started>> data\claude_logs\stack.log

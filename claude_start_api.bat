@echo off
rem Helper made by Claude: starts only the API, on port 8001
cd /d "%~dp0"
start "QA API 8001" /min cmd /c ".venv\Scripts\python.exe -u -m uvicorn api.main:app --port 8001 > data\claude_logs\api.log 2>&1"

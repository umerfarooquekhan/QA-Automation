@echo off
rem Helper made by Claude: one small live run through the API (needs claude_start_stack.bat running)
cd /d "%~dp0"
.venv\Scripts\python.exe -u claude_try_run.py > data\claude_logs\try_run_console.log 2>&1

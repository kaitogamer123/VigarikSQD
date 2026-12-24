@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    .venv\Scripts\python.exe -m dashboard.server
) else if exist "venv\Scripts\python.exe" (
    venv\Scripts\python.exe -m dashboard.server
) else (
    py -3.13 -m dashboard.server
)
pause

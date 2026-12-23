@echo off
setlocal
title WijerCo Ecosystem Live Benchmark

if exist "C:\dev\agentic-rag-ecosystem\.venv\Scripts\python.exe" (
    set REPO_DIR=C:\dev\agentic-rag-ecosystem
) else if exist "C:\dev\agentic-rag\.venv\Scripts\python.exe" (
    set REPO_DIR=C:\dev\agentic-rag
) else (
    echo ERROR: Could not find agentic-rag repo with .venv
    pause
    exit /b 1
)
cd /d "%REPO_DIR%"
set PYTHONPATH=%REPO_DIR%
if not exist logs mkdir logs

echo ============================================================================
echo Running WijerCo Ecosystem Live Benchmark...
echo ============================================================================
echo.

.\.venv\Scripts\python.exe scripts\bench_ecosystem.py --live --out logs\bench_latest.json > logs\bench_latest.txt 2>&1
type logs\bench_latest.txt

echo.
echo ============================================================================
echo Saved JSON : C:\dev\agentic-rag\logs\bench_latest.json
echo Saved Text : C:\dev\agentic-rag\logs\bench_latest.txt
echo ============================================================================
echo.
pause

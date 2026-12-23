@echo off
setlocal
title WijerCo ASR Hardware Benchmark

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
echo Running WijerCo ASR Hardware Benchmark ^& Recommendation Engine...
echo ============================================================================
echo.

if exist "data\asr_bench\manifest.jsonl" (
    .\.venv\Scripts\python.exe scripts\bench_asr.py run --data data\asr_bench --json logs\asr_bench.json --recommend-out logs\asr_recommendation.json > logs\asr_bench_latest.txt 2>&1
) else (
    echo NOTE: No voice clip set found at data\asr_bench\manifest.jsonl - running dry-run recommendation check. > logs\asr_bench_latest.txt
    echo To record your own voice commands on wijerco: .\.venv\Scripts\python.exe scripts\bench_asr.py record --out data\asr_bench >> logs\asr_bench_latest.txt
    echo. >> logs\asr_bench_latest.txt
    .\.venv\Scripts\python.exe scripts\bench_asr.py --dry-run-recommend --recommend-out logs\asr_recommendation.json >> logs\asr_bench_latest.txt 2>&1
)
type logs\asr_bench_latest.txt

echo.
echo ============================================================================
echo Saved Recommendation : %REPO_DIR%\logs\asr_recommendation.json
echo Saved Benchmark Log  : %REPO_DIR%\logs\asr_bench_latest.txt
echo ============================================================================
echo.
pause

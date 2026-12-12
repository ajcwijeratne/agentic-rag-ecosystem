@echo off
REM ============================================================
REM  wijerco search check v1 - 13 Dec 2026
REM  Run on wijerco AFTER wijerco-update.bat and Stop/Start.
REM  Not as administrator. It:
REM   1. checks the search merge fix is here
REM   2. reindexes the WijerCo knowledge base through the running
REM      indexer, which removes the empty divider chunks (no new
REM      embedding needed; takes seconds)
REM   3. runs the 10 golden questions on the default, draft and
REM      client models again (well under US$1)
REM  Log: wijerco_search_check_log.txt next to this file.
REM ============================================================
set "SCLOG=%~dp0wijerco_search_check_log.txt"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=Get-Content -Raw -LiteralPath '%~f0'; $s=$s.Substring($s.IndexOf('#PS'+'START')); Invoke-Expression $s"
echo.
echo Finished. Tell Claude "done".
pause
goto :eof

#PSSTART
$ErrorActionPreference = 'Stop'
$LOG = $env:SCLOG
Set-Content -Path $LOG -Value ''
function say($m) { $l = "[{0}] {1}" -f (Get-Date -f 'HH:mm:ss'), $m; Write-Host $l; Add-Content -Path $LOG -Value $l }
function run($cmdline, [int]$tail = 0) {
  $out = @(cmd /c "$cmdline 2>&1")
  if ($tail -gt 0 -and $out.Count -gt $tail) { $out = $out[-$tail..-1] }
  foreach ($x in $out) { say "   $x" }
  return $LASTEXITCODE
}
try {
  say "wijerco search check v1 on $env:COMPUTERNAME"
  $repo = 'C:\dev\agentic-rag-ecosystem'
  $py = "$repo\.venv\Scripts\python.exe"
  Set-Location $repo
  $ref = ''
  if (Test-Path "$repo\.git\refs\heads\main") { $ref = (Get-Content "$repo\.git\refs\heads\main" -TotalCount 1).Trim() }
  say "   code: $ref"
  if (-not (Select-String -Path "$repo\rag\schema.py" -Pattern 'def is_heading_only' -Quiet)) {
    throw 'the search merge fix is not here yet. Run wijerco-update.bat, then Stop and Start, then this file again.'
  }

  say 'STEP 1  Reindex the WijerCo knowledge base'
  $port = '8005'
  $line = Select-String -Path "$repo\.env" -Pattern '^\s*INDEXER_PORT\s*=\s*(\d+)' -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($line) { $port = $line.Matches[0].Groups[1].Value }
  try {
    $r = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$port/index/wijerco" -ContentType 'application/json' -Body '{}' -TimeoutSec 900
    say ("   files {0}, chunks {1}, embedded {2}, removed {3}" -f $r.files_indexed, $r.chunks_total, $r.chunks_embedded, $r.chunks_removed)
    if ($null -eq $r.chunks_removed) { say '   the indexer is still on the old code: use Stop and Start, then run this file again' }
  } catch {
    say "   reindex failed: $_"
  }

  say 'STEP 2  Golden questions on three models (takes a few minutes)'
  $rc = run "$py deploy\golden_compare.py" 50
  say "   exit $rc"
  say 'ALL DONE.'
} catch {
  say "FAILED: $_"
}

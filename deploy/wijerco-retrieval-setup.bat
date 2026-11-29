@echo off
REM ============================================================
REM  wijerco retrieval setup v1 - 30 Nov 2026
REM  Run on wijerco AFTER wijerco-update.bat and Stop/Start.
REM  Not as administrator. It:
REM   1. downloads the search reranker for ONNX Runtime (about
REM      90 MB, no torch) and checks it ranks a relevant passage
REM      above an unrelated one
REM   2. runs the 10 golden questions on the default, draft and
REM      client models again (well under US$1)
REM  The running brain picks the reranker up within 5 minutes; no
REM  restart needed. Log: wijerco_retrieval_setup_log.txt next to
REM  this file.
REM ============================================================
set "RSLOG=%~dp0wijerco_retrieval_setup_log.txt"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=Get-Content -Raw -LiteralPath '%~f0'; $s=$s.Substring($s.IndexOf('#PS'+'START')); Invoke-Expression $s"
echo.
echo Finished. Tell Claude "done".
pause
goto :eof

#PSSTART
$ErrorActionPreference = 'Stop'
$LOG = $env:RSLOG
Set-Content -Path $LOG -Value ''
function say($m) { $l = "[{0}] {1}" -f (Get-Date -f 'HH:mm:ss'), $m; Write-Host $l; Add-Content -Path $LOG -Value $l }
function run($cmdline, [int]$tail = 0) {
  $out = @(cmd /c "$cmdline 2>&1")
  if ($tail -gt 0 -and $out.Count -gt $tail) { $out = $out[-$tail..-1] }
  foreach ($x in $out) { say "   $x" }
  return $LASTEXITCODE
}
try {
  say "wijerco retrieval setup v1 on $env:COMPUTERNAME"
  $repo = 'C:\dev\agentic-rag-ecosystem'
  $py = "$repo\.venv\Scripts\python.exe"
  Set-Location $repo
  say ('   code: ' + ((cmd /c 'git log -1 --oneline') | Select-Object -First 1))
  if (-not (Test-Path "$repo\deploy\reranker_setup.py")) { throw 'the retrieval fix is not here yet. Run wijerco-update.bat, then Stop and Start, then this file again.' }

  say 'STEP 1  Reranker'
  $rc = run "$py deploy\reranker_setup.py" 12
  if ($rc -ne 0) { throw "reranker setup failed (exit $rc)" }

  say 'STEP 2  Golden questions on three models (takes a few minutes)'
  $rc2 = run "$py deploy\golden_compare.py" 50
  say "   exit $rc2"
  say 'ALL DONE.'
} catch {
  say "FAILED: $_"
}

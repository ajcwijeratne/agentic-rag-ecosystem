@echo off
REM ============================================================
REM  wijerco Phase 4 check v1 - 29 Nov 2026
REM  Run on wijerco AFTER wijerco-update.bat and Stop/Start.
REM  Not as administrator. It:
REM   1. checks the brain runs Phase 4 and shows the model policy
REM   2. calls the draft and client models: a plain answer and a
REM      tool round trip on each (a few cents)
REM   3. runs the 10 golden questions on the cheap default, the
REM      draft model and the client model (well under US$1)
REM   4. builds this week's report as a preview (not sent)
REM  Changes no settings. Log: wijerco_phase4_check_log.txt
REM  next to this file.
REM ============================================================
set "P4LOG=%~dp0wijerco_phase4_check_log.txt"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=Get-Content -Raw -LiteralPath '%~f0'; $s=$s.Substring($s.IndexOf('#PS'+'START')); Invoke-Expression $s"
echo.
echo Finished. Tell Claude "done".
pause
goto :eof

#PSSTART
$ErrorActionPreference = 'Stop'
$LOG = $env:P4LOG
Set-Content -Path $LOG -Value ''
function say($m) { $l = "[{0}] {1}" -f (Get-Date -f 'HH:mm:ss'), $m; Write-Host $l; Add-Content -Path $LOG -Value $l }
function run($cmdline, [int]$tail = 0) {
  $out = @(cmd /c "$cmdline 2>&1")
  if ($tail -gt 0 -and $out.Count -gt $tail) { $out = $out[-$tail..-1] }
  foreach ($x in $out) { say "   $x" }
  return $LASTEXITCODE
}
try {
  say "wijerco Phase 4 check v1 on $env:COMPUTERNAME"
  $repo = 'C:\dev\agentic-rag-ecosystem'
  $py = "$repo\.venv\Scripts\python.exe"
  $o = 'http://127.0.0.1:8000'
  Set-Location $repo
  say ('   code: ' + ((cmd /c 'git log -1 --oneline') | Select-Object -First 1))

  say 'STEP 1  Model policy'
  if (-not (Test-Path "$repo\orchestrator\model_policy.py")) { throw 'Phase 4 code is not here yet. Run wijerco-update.bat, then Stop and Start, then this file again.' }
  $pol = Invoke-RestMethod "$o/models/policy" -TimeoutSec 30
  foreach ($job in 'draft','client') {
    $j = $pol.$job
    say ("   {0}: {1} ({2})" -f $job, $j.label, $j.reason)
  }

  say 'STEP 2  Live model check'
  $rc = run "$py deploy\phase4_model_check.py" 20
  say "   exit $rc"

  say 'STEP 3  Golden questions on three models (takes a few minutes)'
  $rc2 = run "$py deploy\golden_compare.py" 45
  say "   exit $rc2"

  say 'STEP 4  This week so far (preview, not sent)'
  $wr = Invoke-RestMethod "$o/reports/weekly/preview" -Method Post -TimeoutSec 60
  foreach ($line in ($wr.text -split "`n")) { say "   $line" }

  if ($rc -ne 0) { say 'DONE WITH A PROBLEM: a model check failed (see STEP 2).' }
  else { say 'ALL DONE.' }
} catch {
  say "FAILED: $_"
}

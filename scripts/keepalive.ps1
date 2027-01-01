# =============================================================================
# Keep-alive (Windows). Run every 2 minutes and at logon by the "Apex Keepalive"
# scheduled task. For each core web service (orchestrator on 8000 and the three
# agents on 8001-8003) it checks whether anything is listening on the port and,
# if not, starts that one service the same way scripts\start_all.ps1 does.
#
# It NEVER stops or restarts anything that is running, so unlike start_all.ps1
# it is safe to run repeatedly. The daemon and Telegram bot are started once if
# missing, by scripts\ensure_channels.ps1 (called at the end of this script).
# Log: logs\keepalive.log
# =============================================================================

$ProjectRoot = Split-Path $PSScriptRoot -Parent
Set-Location $ProjectRoot
$Py = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
New-Item -ItemType Directory -Force -Path "logs" | Out-Null
if (-not (Test-Path $Py)) { exit 1 }

if (Test-Path ".env") {
    Get-Content ".env" | ForEach-Object {
        if ($_ -match '^\s*([^#][^=]+)=(.*)$') {
            $val = ($matches[2] -split '#', 2)[0].Trim().Trim('"').Trim("'")
            [System.Environment]::SetEnvironmentVariable($matches[1].Trim(), $val, "Process")
        }
    }
}

$services = @(
    @{ Name = "orchestrator";     Port = 8000; Module = "orchestrator.main" },
    @{ Name = "local_data_agent"; Port = 8001; Module = "agents.local_data_agent" },
    @{ Name = "search_agent";     Port = 8002; Module = "agents.search_agent" },
    @{ Name = "cloud_agent";      Port = 8003; Module = "agents.cloud_agent" }
)

foreach ($s in $services) {
    $listening = Get-NetTCPConnection -LocalPort $s.Port -State Listen -ErrorAction SilentlyContinue
    if ($listening) { continue }
    $proc = Start-Process $Py `
        -ArgumentList "-m $($s.Module)" `
        -RedirectStandardOutput "logs\$($s.Name).log" `
        -RedirectStandardError  "logs\$($s.Name).err" `
        -WorkingDirectory $ProjectRoot `
        -PassThru -WindowStyle Hidden
    $proc.Id | Out-File "logs\$($s.Name).pid" -Encoding ASCII
    Add-Content "logs\keepalive.log" "$(Get-Date -Format o) port $($s.Port) was not listening; started $($s.Name) (pid $($proc.Id))"
}

# Daemon + Telegram bot: started once if missing (see ensure_channels.ps1).
& "$PSScriptRoot\ensure_channels.ps1"


# =============================================================================
# One-time: make Apex start at Windows startup even when nobody is signed in.
# Run this ON THE MINI PC, in a normal PowerShell window, from the repo folder:
#
#   powershell -ExecutionPolicy Bypass -File scripts\register_boot_task.ps1
#
# Windows asks for the account password in its own secure prompt. The password
# goes straight to Task Scheduler; it is never written to a file or a log.
# Re-running is safe: the existing task is replaced and the startup file is
# only changed once.
#
# What it does:
#   1. Replaces the "Apex Keepalive" task with one that runs at startup and
#      every 2 minutes, with or without a sign-in. It starts the orchestrator
#      and agents (ports 8000-8003) if down, and the daemon and Telegram bot
#      if not running (scripts\keepalive.ps1 + scripts\ensure_channels.ps1).
#   2. Changes the Startup-folder file autostart-wijerco.bat so its two lines
#      that start the daemon and the Telegram bot call ensure_channels.ps1
#      instead. Otherwise signing in after a boot would start second copies.
#      The original is saved as logs\autostart-wijerco.bat.orig.
# =============================================================================

$ProjectRoot = Split-Path $PSScriptRoot -Parent
$me = "$env:USERDOMAIN\$env:USERNAME"
$cred = Get-Credential -UserName $me -Message "Windows password for $me (used to run Apex at startup without a sign-in)"
if (-not $cred) { Write-Host "Cancelled."; exit 1 }

$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$ProjectRoot\scripts\keepalive.ps1`""
$startup = New-ScheduledTaskTrigger -AtStartup
$repeat  = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 2)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 5)

if (Get-ScheduledTask -TaskName "Apex Keepalive" -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName "Apex Keepalive" -Confirm:$false
}
try {
    Register-ScheduledTask -TaskName "Apex Keepalive" -Action $action -Trigger @($startup, $repeat) `
        -Settings $settings -User $cred.UserName -Password $cred.GetNetworkCredential().Password `
        -RunLevel Limited `
        -Description "Starts Apex orchestrator, core agents, daemon and Telegram bot if not running, at startup and every 2 minutes, with or without a sign-in. Never stops anything." | Out-Null
    Write-Host "[ok] Apex Keepalive will now run at startup without a sign-in." -ForegroundColor Green
} catch {
    Write-Host "[failed] $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "The old task was removed; re-run this script or tell Claude." -ForegroundColor Yellow
    exit 1
}

# --- Startup-folder file: stop it starting second copies ----------------------
$bat = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup\autostart-wijerco.bat"
if (Test-Path $bat) {
    $lines = Get-Content $bat
    if ($lines -match 'ensure_channels') {
        Write-Host "[skip] startup file already uses ensure_channels.ps1." -ForegroundColor DarkGray
    } elseif (($lines -match 'WijerCo Daemon') -and ($lines -match 'WijerCo Telegram bot')) {
        New-Item -ItemType Directory -Force -Path (Join-Path $ProjectRoot "logs") | Out-Null
        Copy-Item $bat (Join-Path $ProjectRoot "logs\autostart-wijerco.bat.orig") -Force
        $out = foreach ($l in $lines) {
            if ($l -match 'WijerCo Daemon') {
                'start "" /min powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%REPO%\scripts\ensure_channels.ps1"'
            } elseif ($l -match 'WijerCo Telegram bot') {
                # handled by ensure_channels.ps1 above
            } else { $l }
        }
        Set-Content $bat $out -Encoding ascii
        Write-Host "[ok] startup file now starts the daemon and Telegram bot only if not already running." -ForegroundColor Green
    } else {
        Write-Host "[warn] startup file looks different from expected; left unchanged. Tell Claude." -ForegroundColor Yellow
    }
} else {
    Write-Host "[skip] no autostart-wijerco.bat in the Startup folder." -ForegroundColor DarkGray
}

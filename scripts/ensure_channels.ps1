# =============================================================================
# Make sure the operating daemon and the Telegram bot are running, exactly once.
#
# Safe to run any number of times, from any launcher (keepalive task, the
# sign-in startup file, by hand). It looks for a running process by its command
# line (`-m orchestrator.daemon`, `-m channels.telegram_bot`), so a copy started
# by ANY launcher counts, and it never stops anything. A Windows venv
# python.exe shows up as a launcher + child pair for one program; either one
# counts as "running".
#
# Telegram is only started if a bot token is in .env, as in start_channels.ps1.
# Log: logs\keepalive.log
# =============================================================================

$ProjectRoot = Split-Path $PSScriptRoot -Parent
Set-Location $ProjectRoot
$Py = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
New-Item -ItemType Directory -Force -Path "logs" | Out-Null
if (-not (Test-Path $Py)) { exit 1 }

$envFile = Join-Path $ProjectRoot ".env"
if (Test-Path $envFile) {
    Get-Content $envFile | ForEach-Object {
        if ($_ -match '^\s*([^#][^=]+)=(.*)$') {
            $val = ($matches[2] -split '#', 2)[0].Trim().Trim('"').Trim("'")
            [System.Environment]::SetEnvironmentVariable($matches[1].Trim(), $val, "Process")
        }
    }
}

function Test-ModuleRunning($module) {
    $pattern = "-m\s+" + [regex]::Escape($module) + "(\s|$)"
    [bool](Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -match $pattern })
}

function Start-Once($name, $module) {
    if (Test-ModuleRunning $module) { return }
    $proc = Start-Process $Py `
        -ArgumentList "-m $module" `
        -RedirectStandardOutput "logs\$name.log" `
        -RedirectStandardError  "logs\$name.err" `
        -WorkingDirectory $ProjectRoot `
        -PassThru -WindowStyle Hidden
    $proc.Id | Out-File "logs\$name.pid" -Encoding ASCII
    Add-Content "logs\keepalive.log" "$(Get-Date -Format o) $name was not running; started it (pid $($proc.Id))"
}

Start-Once "daemon" "orchestrator.daemon"

$hasTelegramToken = (Test-Path $envFile) -and
    [bool](Select-String -Path $envFile -Pattern "^(TELEGRAM_BOT_TOKEN|APPRISE_TELEGRAM_TOKEN)=.+" -Quiet -ErrorAction SilentlyContinue)
if ($hasTelegramToken) { Start-Once "telegram" "channels.telegram_bot" }

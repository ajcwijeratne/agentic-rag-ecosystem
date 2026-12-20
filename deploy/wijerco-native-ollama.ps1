# wijerco-native-ollama.ps1  (15 Nov 2026)
# Moves Ollama on wijerco out of Docker and onto Windows itself.
# 1 download installer  2 stop the Docker Ollama  3 install  4 copy models across
# 5 set .env (backup kept)  6 time each model, one at a time  7 send the log home.
# Safe to run twice: finished steps are skipped.
$ErrorActionPreference = 'Continue'
$here = $PSScriptRoot
$log = Join-Path $here 'wijerco_native_ollama_log.txt'
$api = 'http://127.0.0.1:11434'
function Say($m) { $line = "{0}  {1}" -f (Get-Date -Format 'HH:mm:ss'), $m; Write-Host $line; Add-Content -Path $log -Value $line -Encoding UTF8 }
function ApiUp { try { Invoke-RestMethod "$api/api/version" -TimeoutSec 4 | Out-Null; $true } catch { $false } }
function NativeVersion { try { (Invoke-RestMethod "$api/api/version" -TimeoutSec 4).version } catch { '' } }
function Models { try { @((Invoke-RestMethod "$api/api/tags" -TimeoutSec 15).models | ForEach-Object { $_.name }) } catch { @() } }
Set-Content -Path $log -Value "wijerco native ollama, $(Get-Date -Format 'yyyy-MM-dd HH:mm')" -Encoding UTF8

$repo = if (Test-Path 'C:\dev\agentic-rag-ecosystem\docker-compose.yml') { 'C:\dev\agentic-rag-ecosystem' } else { 'C:\dev\agentic-rag' }
$exe = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'
$setup = Join-Path $here 'OllamaSetup.exe'
$want = 1857663944
Say "repo: $repo"

# 1. Installer (1.86 GB, resumes if interrupted)
if (-not (Test-Path $exe)) {
    for ($try = 1; $try -le 6; $try++) {
        if ((Test-Path $setup) -and (Get-Item $setup).Length -eq $want) { break }
        Say "downloading installer, attempt $try (1.86 GB)"
        & curl.exe -L --fail -C - -o $setup 'https://github.com/ollama/ollama/releases/download/v0.40.16/OllamaSetup.exe'
    }
    if (-not ((Test-Path $setup) -and (Get-Item $setup).Length -eq $want)) { Say 'STOP: installer download incomplete. Run this file again to resume.'; exit 1 }
    Say 'installer downloaded'
} else { Say 'native Ollama already installed, skipping download' }

# 2. Stop the Docker Ollama so port 11434 is free. Container and its models are kept.
$dockerOk = $false
try { docker info 2>$null | Out-Null; $dockerOk = ($LASTEXITCODE -eq 0) } catch {}
if ($dockerOk -and (@(docker ps -a --format '{{.Names}}') -contains 'ollama')) {
    docker stop ollama 2>$null | Out-Null
    Say 'Docker Ollama container stopped'
} else { Say "Docker Ollama container not stopped (docker ready: $dockerOk)" }

# 3. Install
if (-not (Test-Path $exe)) {
    Say 'installing Ollama (silent)'
    $p = Start-Process -FilePath $setup -ArgumentList '/VERYSILENT', '/NORESTART', '/SUPPRESSMSGBOXES' -PassThru
    $p.WaitForExit(600000) | Out-Null
    for ($i = 0; $i -lt 30 -and -not (Test-Path $exe); $i++) { Start-Sleep 4 }
    if (-not (Test-Path $exe)) { Say "STOP: ollama.exe not found at $exe after install"; exit 1 }
}
for ($i = 0; $i -lt 15 -and -not (ApiUp); $i++) { if ($i -eq 3) { Start-Process -WindowStyle Hidden -FilePath $exe -ArgumentList 'serve' }; Start-Sleep 4 }
if (-not (ApiUp)) { Say 'STOP: native Ollama is installed but not answering on 127.0.0.1:11434'; exit 1 }
Say "native Ollama answering, version $(NativeVersion)"

# 4. Models: copy from the Docker container to avoid a 13 GB re-download, then pull anything missing.
$needed = @('nomic-embed-text:latest', 'llama3:latest', 'qwen3:4b', 'qwen3:8b')
if ($dockerOk -and (@(Models) | Where-Object { $needed -contains $_ }).Count -lt $needed.Count) {
    $dst = Join-Path $env:USERPROFILE '.ollama\models'
    New-Item -ItemType Directory -Force $dst | Out-Null
    Say 'copying models out of Docker (several minutes)'
    docker cp 'ollama:/root/.ollama/models/.' $dst 2>&1 | Select-Object -Last 1 | ForEach-Object { Say "  docker cp: $_" }
    Start-Sleep 3
}
foreach ($m in $needed) {
    if (@(Models) -contains $m) { Say "model present: $m"; continue }
    Say "pulling $m"
    try { $r = Invoke-RestMethod -Uri "$api/api/pull" -Method Post -Body (@{ model = $m; stream = $false } | ConvertTo-Json) -ContentType 'application/json' -TimeoutSec 5400; Say "  pull ${m}: $($r.status)" } catch { Say "  pull $m FAILED: $($_.Exception.Message)" }
}
Say ('native models: ' + ((Models) -join ', '))

# 5. .env: point the system at the native Ollama. OLLAMA_MODEL is left alone until timings are read.
$envFile = Join-Path $repo '.env'
if (Test-Path $envFile) {
    Copy-Item $envFile "$envFile.bak-native-ollama-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
    $lines = [System.Collections.Generic.List[string]](Get-Content $envFile)
    $set = [ordered]@{ OLLAMA_NATIVE = '1'; OLLAMA_BASE_URL = $api; EMBED_URL = "$api/api/embeddings"; OLLAMA_NUM_CTX = '8192'; OLLAMA_TIMEOUT_S = '600' }
    foreach ($k in $set.Keys) {
        $idx = -1; for ($i = 0; $i -lt $lines.Count; $i++) { if ($lines[$i] -match "^\s*$k\s*=") { $idx = $i; break } }
        if ($idx -ge 0) { $lines[$idx] = "$k=$($set[$k])" } else { $lines.Add("$k=$($set[$k])") }
    }
    [System.IO.File]::WriteAllLines($envFile, $lines, (New-Object System.Text.UTF8Encoding $false))
    Say ('.env updated (backup kept): ' + (($set.Keys | ForEach-Object { "$_=$($set[$_])" }) -join '; '))
} else { Say "WARN: no .env at $envFile" }

# 6. Timings. One model at a time, unloaded after each run, hidden reasoning off.
$prompt = 'You are a department lead at a higher education advisory firm. In 120 words, draft a reply to a client asking for a one-page summary of first-year online attrition drivers. Be specific.'
foreach ($m in @('qwen3:4b', 'qwen3:8b', 'llama3:latest')) {
    if (-not (@(Models) -contains $m)) { Say "TIMING ${m}: not installed, skipped"; continue }
    try {
        $b = @{ model = $m; prompt = $prompt; stream = $false; keep_alive = 0; options = @{ num_ctx = 4096; num_predict = 180 } }
        if ($m -like 'qwen3*') { $b.think = $false }
        $sw = [Diagnostics.Stopwatch]::StartNew()
        $r = Invoke-RestMethod -Uri "$api/api/generate" -Method Post -Body ($b | ConvertTo-Json -Depth 4) -ContentType 'application/json' -TimeoutSec 600
        $sw.Stop()
        $tps = if ($r.eval_duration) { [math]::Round($r.eval_count / ($r.eval_duration / 1e9), 1) } else { 0 }
        $ptps = if ($r.prompt_eval_duration) { [math]::Round($r.prompt_eval_count / ($r.prompt_eval_duration / 1e9), 1) } else { 0 }
        Say ("TIMING {0}: {1}s total, load {2}s, reads {3} tok/s, writes {4} tok/s, {5} tokens out" -f $m, [math]::Round($sw.Elapsed.TotalSeconds, 1), [math]::Round($r.load_duration / 1e9, 1), $ptps, $tps, $r.eval_count)
        $txt = ("$($r.response)" -replace '\s+', ' ')
        Say ('  sample: ' + $txt.Substring(0, [math]::Min(220, $txt.Length)))
    } catch { Say "TIMING $m failed: $($_.Exception.Message)" }
    Start-Sleep 5
}
Say 'done. Next: run wijerco-update-v8.bat, then Stop RAG Ecosystem, then Start RAG Ecosystem.'
$ts = 'C:\Program Files\Tailscale\tailscale.exe'
if (Test-Path $ts) { & $ts file cp $log 'wijwork:' 2>&1 | ForEach-Object { Say "taildrop: $_" } }

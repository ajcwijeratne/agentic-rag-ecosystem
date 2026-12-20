# =============================================================================
# AGENTIC RAG ECOSYSTEM — Graceful shutdown (Windows)
#   1. Stop Python services (.venv) via stop_all.ps1
#   2. Bring the Docker stack down (containers stop; named volumes are kept)
# Docker Desktop itself is left running.
# =============================================================================

param(
    [switch]$KeepOllama
)

$ProjectRoot = Split-Path $PSScriptRoot -Parent
Set-Location $ProjectRoot

function Get-EnvValue($key, $default) {
    $envFile = Join-Path $ProjectRoot ".env"
    if (Test-Path $envFile) {
        $line = Select-String -Path $envFile -Pattern "^\s*$key\s*=" -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($line) {
            $v = ($line.Line -split '=', 2)[1]
            $v = ($v -split '#', 2)[0].Trim().Trim('"').Trim("'")
            if ($v) { return $v }
        }
    }
    return $default
}

Write-Host "`n=== Stopping Python services ===" -ForegroundColor Cyan
& "$PSScriptRoot\stop_all.ps1"

$ollamaNative = (Get-EnvValue "OLLAMA_NATIVE" "0").ToLower() -in @("1", "true", "yes", "on")
if ($ollamaNative) {
    if ($KeepOllama) {
        Write-Host "`n[info] Native Ollama kept running (-KeepOllama passed)" -ForegroundColor Yellow
    } else {
        Write-Host "`n=== Stopping native Ollama ===" -ForegroundColor Cyan
        $ollamaProcs = Get-Process -Name "ollama" -ErrorAction SilentlyContinue
        if ($ollamaProcs) {
            foreach ($p in $ollamaProcs) {
                try {
                    Stop-Process -Id $p.Id -Force -ErrorAction Stop
                    Write-Host "[stop] Native Ollama (PID $($p.Id))" -ForegroundColor Yellow
                } catch {
                    Write-Host "[warn] Could not stop Ollama (PID $($p.Id)): $($_.Exception.Message)" -ForegroundColor Red
                }
            }
        } else {
            Write-Host "[info] Native Ollama was not running" -ForegroundColor DarkGray
        }
    }
}

Write-Host "`n=== Stopping Docker stack ===" -ForegroundColor Cyan
docker compose down
if ($LASTEXITCODE -ne 0) { docker-compose down }

Write-Host "`nEcosystem stopped. Data volumes (Qdrant, n8n, Ollama models) are preserved." -ForegroundColor Green
Start-Sleep -Seconds 3

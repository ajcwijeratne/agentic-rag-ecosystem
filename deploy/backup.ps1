<#
.SYNOPSIS
  Nightly backup of the agentic-rag-ecosystem brain: SQLite data, .env, cost log,
  and a snapshot of every Qdrant collection. Written for Stage 1 item 4 of the
  product finalisation plan (29 Aug 2026) - a single-node system with no tested
  backup is a prototype.

.PARAMETER RepoRoot
  Path to the agentic-rag repo (contains data/, logs/, .env, docker-compose.yml).
  Auto-detects between wijwork's clone (C:\dev\agentic-rag) and wijerco's
  clone (C:\dev\agentic-rag-ecosystem) so this script runs unmodified on
  either machine; pass -RepoRoot explicitly to override.

.PARAMETER BackupRoot
  Where finished backup archives land. Defaults to a OneDrive folder so backups
  get off this machine automatically via OneDrive sync (a cheap stand-in for
  "second machine or cloud storage" - point this at wijerco or real cloud
  storage instead if you'd rather not rely on OneDrive).

.PARAMETER KeepDays
  How many days of backups to retain locally before pruning. Default 14.

.PARAMETER QdrantUrl
  Base URL for the Qdrant HTTP API. Default matches .env's QDRANT_URL.
#>
param(
    [string]$RepoRoot = $(if (Test-Path "C:\dev\agentic-rag-ecosystem\docker-compose.yml") { "C:\dev\agentic-rag-ecosystem" } else { "C:\dev\agentic-rag" }),
    [string]$BackupRoot = "C:\Users\ajwij\OneDrive\Documents\Agents\agentic-rag-backups",
    [int]$KeepDays = 14,
    [string]$QdrantUrl = "http://localhost:6333",
    [switch]$IncludeEnv,
    [switch]$EncryptEnv
)

$ErrorActionPreference = "Stop"
$ts = Get-Date -Format "yyyyMMdd-HHmmss"
$staging = Join-Path $env:TEMP "agentic-rag-backup-$ts"
$manifest = @{ timestamp = $ts; repo_root = $RepoRoot; files = @(); qdrant_collections = @() }

Write-Host "=== Backup $ts starting ==="
New-Item -ItemType Directory -Force -Path $staging | Out-Null

# 1. data/ (media.db incl. outcomes table, harness.db, sessions.db, evals.db,
#    state json, dashboard cache, harness_backups)
$dataSrc = Join-Path $RepoRoot "data"
$dataDst = Join-Path $staging "data"
if (Test-Path $dataSrc) {
    Copy-Item -Path $dataSrc -Destination $dataDst -Recurse -Force
    # data\models holds downloaded model files (the search reranker, about
    # 90 MB, 30 Nov 2026). They download again on demand, so leave them out.
    $modelsDst = Join-Path $dataDst "models"
    if (Test-Path $modelsDst) { Remove-Item -Path $modelsDst -Recurse -Force }

    # SQLite online backup for all .db files to prevent torn WAL pages
    $py = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (-not (Test-Path $py)) {
        $pyCmd = Get-Command python -ErrorAction SilentlyContinue
        if ($pyCmd) { $py = $pyCmd.Source }
    }

    $dbFiles = Get-ChildItem -Path $dataSrc -Filter "*.db" -Recurse -File -ErrorAction SilentlyContinue
    if ($py -and (Test-Path $py)) {
        $backupPyScript = "import sqlite3, sys; s = sqlite3.connect(sys.argv[1]); d = sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()"
        foreach ($db in $dbFiles) {
            $rel = $db.FullName.Substring($dataSrc.Length + 1)
            $target = Join-Path $dataDst $rel
            $targetDir = Split-Path $target -Parent
            if (-not (Test-Path $targetDir)) { New-Item -ItemType Directory -Force -Path $targetDir | Out-Null }
            try {
                & $py -c $backupPyScript $db.FullName $target
                if ($LASTEXITCODE -ne 0) { throw "exit code $LASTEXITCODE" }
                Remove-Item "$target-wal" -Force -ErrorAction SilentlyContinue
                Remove-Item "$target-shm" -Force -ErrorAction SilentlyContinue
            } catch {
                Write-Warning "Python sqlite3 backup failed for $($db.Name), falling back to Copy-Item: $($_.Exception.Message)"
                Copy-Item $db.FullName $target -Force
            }
        }
    } else {
        Write-Warning "Python unavailable; SQLite files copied directly without online backup"
    }

    Get-ChildItem $dataDst -Recurse -File | ForEach-Object {
        $manifest.files += @{ path = "data\$($_.FullName.Substring($dataDst.Length+1))"; bytes = $_.Length }
    }
    Write-Host "OK  data/ -> $((Get-ChildItem $dataDst -Recurse -File | Measure-Object).Count) files"
} else {
    Write-Warning "MISSING data/ at $dataSrc"
}

# 2. logs/cost_log.jsonl
$costLog = Join-Path $RepoRoot "logs\cost_log.jsonl"
if (Test-Path $costLog) {
    New-Item -ItemType Directory -Force -Path (Join-Path $staging "logs") | Out-Null
    Copy-Item $costLog (Join-Path $staging "logs\cost_log.jsonl") -Force
    $manifest.files += @{ path = "logs\cost_log.jsonl"; bytes = (Get-Item $costLog).Length }
    Write-Host "OK  logs/cost_log.jsonl"
} else {
    Write-Warning "MISSING logs/cost_log.jsonl at $costLog"
}

# 3. .env (cloud security: excluded from OneDrive by default to prevent secret leakage)
$envFile = Join-Path $RepoRoot ".env"
if (Test-Path $envFile) {
    if ($IncludeEnv) {
        Write-Warning "[SECURITY WARNING] -IncludeEnv specified: Backing up plaintext .env into OneDrive backup!"
        Copy-Item $envFile (Join-Path $staging ".env") -Force
        $manifest.files += @{ path = ".env"; bytes = (Get-Item $envFile).Length; encrypted = $false }
        Write-Host "OK  .env (plaintext included via -IncludeEnv)"
    } elseif ($EncryptEnv) {
        $secStr = ConvertTo-SecureString (Get-Content $envFile -Raw) -AsPlainText -Force
        $encData = ConvertFrom-SecureString $secStr
        $encPath = Join-Path $staging ".env.encrypted"
        Set-Content -Path $encPath -Value $encData
        $manifest.files += @{ path = ".env.encrypted"; bytes = (Get-Item $encPath).Length; encrypted = $true; mechanism = "DPAPI" }
        Write-Host "OK  .env (encrypted via DPAPI -> .env.encrypted)"
    } else {
        Write-Host "SKIP .env kept out of cloud backup archive (use -IncludeEnv or -EncryptEnv to opt in)" -ForegroundColor Yellow
        $manifest.env_excluded = $true
    }
} else {
    Write-Warning "MISSING .env at $envFile"
}

# 4. Qdrant: snapshot every collection, download the snapshot file
$qdrantDst = Join-Path $staging "qdrant_snapshots"
New-Item -ItemType Directory -Force -Path $qdrantDst | Out-Null
try {
    $collections = (Invoke-RestMethod -Uri "$QdrantUrl/collections" -Method Get).result.collections
    foreach ($c in $collections) {
        $name = $c.name
        try {
            $snap = Invoke-RestMethod -Uri "$QdrantUrl/collections/$name/snapshots" -Method Post
            $snapName = $snap.result.name
            $outDir = Join-Path $qdrantDst $name
            New-Item -ItemType Directory -Force -Path $outDir | Out-Null
            $outFile = Join-Path $outDir $snapName
            Invoke-WebRequest -Uri "$QdrantUrl/collections/$name/snapshots/$snapName" -OutFile $outFile -UseBasicParsing
            $bytes = (Get-Item $outFile).Length
            $manifest.qdrant_collections += @{ name = $name; snapshot = $snapName; bytes = $bytes }
            Write-Host "OK  qdrant/$name -> $snapName ($bytes bytes)"
            # clean up the snapshot on the server side once we have our copy
            Invoke-RestMethod -Uri "$QdrantUrl/collections/$name/snapshots/$snapName" -Method Delete | Out-Null
        } catch {
            Write-Warning "FAIL qdrant snapshot for $name : $($_.Exception.Message)"
        }
    }
} catch {
    Write-Warning "Qdrant unreachable at $QdrantUrl - skipping snapshots: $($_.Exception.Message)"
}

# 5. Zip it up and drop the staging copy
New-Item -ItemType Directory -Force -Path $BackupRoot | Out-Null
$manifest | ConvertTo-Json -Depth 6 | Set-Content (Join-Path $staging "manifest.json")
$archive = Join-Path $BackupRoot "agentic-rag-backup-$ts.zip"
Compress-Archive -Path (Join-Path $staging "*") -DestinationPath $archive -Force
Remove-Item -Recurse -Force $staging

$archiveSize = (Get-Item $archive).Length
Write-Host "=== Backup complete: $archive ($([math]::Round($archiveSize/1MB,1)) MB) ==="

# 6. Prune backups older than KeepDays
$cutoff = (Get-Date).AddDays(-$KeepDays)
Get-ChildItem $BackupRoot -Filter "agentic-rag-backup-*.zip" | Where-Object { $_.LastWriteTime -lt $cutoff } | ForEach-Object {
    Write-Host "Pruning old backup: $($_.Name)"
    Remove-Item $_.FullName -Force
}

Write-Host "=== Done ==="

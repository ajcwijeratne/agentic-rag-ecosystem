# WijerCo Agentic System — Operations Runbook

Consolidated operational guide for the production Windows environment across both nodes:
- **`wijerco`**: The always-on headless production mini-PC (Windows 11, 16 GB RAM). Hosts the orchestrator, daemon, Qdrant, native Ollama, personal Google sync, Telegram/email channels, n8n, and is served over Tailscale.
- **`wijwork`**: The primary developer and GPU workstation (Windows 11). Hosts voice recognition & synthesis, screen awareness, local coding environment, and the remote watchdog monitor.

Last verified against the live system: **December 2026**.

---

## 1. Boot, Restart & Port Guards

### Launching the Ecosystem
The recommended launcher on either machine is the root shortcut:
```cmd
Start RAG Ecosystem.bat
```
This runs `scripts\launch.ps1` with execution policy bypassed for the process:
1. **Docker Engine**: Checks if Docker Desktop is running; launches it if down and waits for engine readiness.
2. **Infrastructure Stack**:
   - If `OLLAMA_NATIVE=1`, boots containerized Qdrant, n8n, and SearXNG, leaving Ollama to run natively on Windows.
   - If `OLLAMA_NATIVE=0`, boots all four containers via `docker compose up -d`.
   - Waits for healthchecks on Qdrant (`http://localhost:6333/healthz`), Ollama (`/api/tags`), n8n (`http://localhost:5678`), and SearXNG (`http://localhost:8080`).
3. **Model Verification**: Validates that required chat (`OLLAMA_MODEL`) and embedding (`EMBED_MODEL`) models exist; automatically pulls missing models.
4. **Python Microservices (`scripts\start_all.ps1`)**:
   - **Port Guard & Stale Process Cleanup**: Queries `Get-NetTCPConnection` across ports `8000, 8001, 8002, 8003, 8004, 8005, 8006, 8009`. Forces termination of any lingering PID to prevent zombie processes from locking ports. If an administrator-owned process holds a port and cannot be killed, the script halts and warns immediately rather than launching broken duplicates.
   - Clears stale `.pid` files under `logs/`.
   - Starts all 8 core services using `.venv\Scripts\python.exe` with redirected stdout/stderr.
5. **Daemon & Channels (`scripts\start_channels.ps1`)**: Starts the operating daemon (`orchestrator.daemon`), Telegram bot (`channels.telegram_bot`), and email poller (`channels.email_poller`) in separate background processes.
6. **Command Centre Launch**: Opens the Command Centre PWA in Edge/Chrome application mode at `http://localhost:8000/app/command_centre.html`.

### Stopping the Ecosystem
To shut down cleanly:
```cmd
Stop RAG Ecosystem.bat
```
This runs `scripts\shutdown.ps1`, which stops processes by PID file, inspects ports 8000–8009 to ensure no orphan process remains, stops native Ollama if configured, and brings down Docker containers while preserving volumes.

---

## 2. Native Windows Ollama (`OLLAMA_NATIVE=1`)

On 16 GB RAM nodes such as `wijerco`, Docker's WSL2 VM memory ceiling can cause 8B/7B models to stall or thrash. Moving Ollama directly onto Windows provides full access to physical RAM and CPU threads.

### Setup & Migration (`deploy/wijerco-native-ollama.ps1`)
To migrate Ollama to native Windows:
1. Run `powershell -ExecutionPolicy Bypass -File deploy\wijerco-native-ollama.ps1`.
2. The script:
   - Downloads and silently installs native Windows Ollama (`%LOCALAPPDATA%\Programs\Ollama\ollama.exe`).
   - Stops the containerized Ollama (`docker stop ollama`).
   - Copies existing models from the Docker volume (`ollama:/root/.ollama/models/.`) to `%USERPROFILE%\.ollama\models\` to prevent re-downloading.
   - Pulls required models (`llama3:latest`, `nomic-embed-text:latest`, `qwen3:4b`, `qwen3:8b`).
   - Updates `.env` with:
     ```env
     OLLAMA_NATIVE=1
     OLLAMA_BASE_URL=http://127.0.0.1:11434
     EMBED_URL=http://127.0.0.1:11434/api/embeddings
     OLLAMA_NUM_CTX=8192
     OLLAMA_TIMEOUT_S=600
     OLLAMA_THINK=0
     ```
   - Benchmarks inference speeds and disables hidden reasoning (`think: false`) for instruct models.

---

## 3. Obsidian Vault & Knowledge Base Sync (Syncthing)

`wijerco` maintains two-way synchronization with `wijwork` using **Syncthing** running as a background scheduled task:
- **Obsidian Vault**: `C:\dev\ObsidianVault` on `wijerco` synced with the live vault on `wijwork` via Syncthing folder `obsidian-vault`.
- **WijerCo Knowledge Base**: `C:\dev\WijerCo` synced via Syncthing folder `wijerco-knowledge`.
- **Backups Destination**: `C:\dev\wijerco-backups` synced via Syncthing folder `wijerco-backups` (send-only).

### Setup Script (`deploy/wijerco-vault-sync.bat` & `wijerco-backup-kb-setup.bat`)
1. Installs Syncthing to `C:\dev\syncthing` and configures it to run headless via `run-hidden.vbs` on user logon.
2. Pairs node IDs and mounts folders with staggered versioning and file-watcher triggers.
3. Automatically sets `OBSIDIAN_VAULT_PATH=C:/dev/ObsidianVault` and `WIJERCO_PATH=C:/dev/WijerCo` in `.env`.
4. Re-indexes collections into Qdrant using the incremental indexer.

---

## 4. Watchdog & Monitoring

Two layers of watchdog monitoring ensure zero-downtime operations:

### Layer 1: Local Service Watchdog (`scripts/watchdog.ps1`)
- Runs every 5 minutes on `wijerco` via Windows Task Scheduler.
- **Port Liveness**: Checks HTTP `/health` or `/` on ports 8000–8006, 8009. Uses a two-strike policy (counter file in `$env:TEMP\rag-watchdog`) so an isolated transient blip never restarts a service, but two consecutive failures trigger an automated restart.
- **Daemon Heartbeat**: Verifies `logs\daemon_heartbeat`. If older than 10 minutes, restarts the daemon.
- **Deep Health**: Probes `http://localhost:8000/health/deep`. If hard dependencies report `"down"` twice, sends an Apprise/Telegram notification.

### Layer 2: Remote Tailscale Watchdog (`C:\dev\wijerco-watchdog\wijerco-watchdog.ps1`)
- Runs every hour (or via Task Scheduler) from `wijwork`.
- Probes `https://wijerco.taila4c185.ts.net/health` over the tailnet (alive if HTTP 200 or 401).
- Alerts via Telegram bot after 2 consecutive failed checks. Reminds every 12 hours while down and dispatches an automated recovery notification upon restoration.
- **Security**: Configuration (`bot_token`, `chat_id`) is stored in `config.json` with owner-only NTFS ACLs; never committed to git.

---

## 5. Hardened Backup & Disaster Recovery

### Nightly Automated Backup (`deploy/backup.ps1`)
Runs nightly at 02:30 via Windows Scheduled Task `AgenticRAG-NightlyBackup` (or `WijerCo Nightly Backup`).
- **Online SQLite Snapshotting**: Safely snapshots all `.db` databases (`media.db`, `harness.db`, `sessions.db`, `records.db`, `ledger.db`) using Python's `sqlite3` online backup API (`src.backup(dst)`). This guarantees zero torn WAL pages without stopping services.
- **Cloud Backup Protection**: Excludes plaintext `.env` from cloud sync destinations (OneDrive) by default.
- **Vector Snapshots**: Issues snapshot requests to Qdrant for all collections (`obsidian_vault`, `wijerco_knowledge`, `agent_memory`, `uploaded_docs`), downloads the `.snapshot` archives, and removes server-side copies.
- **Rotation**: Retains archives for 14 days (`-KeepDays 14`), pruning older zip archives.

### Automated Restore Drill (`deploy/restore_drill.ps1`)
Validates that backups are functional, complete, and restorable without affecting production:
1. Discovers the newest backup in the backup directory.
2. Extracts contents into a throwaway temporary directory.
3. Runs `PRAGMA integrity_check` on all SQLite databases.
4. Restores Qdrant snapshots into temporary collections prefixed with `restore_drill_`.
5. Verifies point counts match manifest metadata.
6. Deletes throwaway collections and cleans up staging files.
7. Logs detailed outcome to `logs/restore_drill.jsonl`.

---

## 6. Security, RBAC & Governance Verification

### Role Verification (`/ops/me`)
Verify that RBAC separates correctly over Tailscale Serve:
```powershell
# Probe from remote node with operator key
Invoke-RestMethod -Uri "https://wijerco.taila4c185.ts.net/ops/me" `
  -Headers @{ "X-API-Key" = "<OPERATOR_KEY>" }
# Expected: {"role": "operator"}

# Verify admin route blocks operator key
try {
  Invoke-RestMethod -Uri "https://wijerco.taila4c185.ts.net/cost" -Method Delete `
    -Headers @{ "X-API-Key" = "<OPERATOR_KEY>" }
} catch {
  Write-Host "Blocked with status: $($_.Exception.Response.StatusCode)"
}
# Expected: 403 Forbidden
```

### Constitution & Guard Verification
Verify constitutional integrity and ledger logging:
```powershell
# Check constitution rules summary
$c = Invoke-RestMethod http://localhost:8000/constitution
Write-Host "Constitution version $($c.version), in force: $($c.in_force), untested: $($c.untested.Count)"

# Check Guard ledger
$ledger = Invoke-RestMethod http://localhost:8000/ledger?limit=10
Write-Host "Recent Guard decisions recorded: $($ledger.items.Count)"
```

---

## 7. Operational Troubleshooting & Gotchas

1. **Interpreter Path**: Always execute scripts with `.venv\Scripts\python.exe`. Bare `python` invokes the system runtime, missing venv packages (`ModuleNotFoundError: fastapi`).
2. **PWA Refresh**: After shipping UI updates, press `Ctrl+F5` in the Command Centre to flush the service worker cache (`cc-shell-v*`).
3. **Firewall / Port 8000**: Port 8000 is intentionally firewalled from non-loopback network connections. Remote access must traverse Tailscale Serve (`https://wijerco.taila4c185.ts.net`).
4. **VOSK Speech Model**: Required only on `wijwork` (the workstation with microphones). `models/` is gitignored; provision using `scripts\download_vosk_model.ps1`.
5. **Zombie Port Locks**: If a service fails to start with `Errno 10048`, run `Stop RAG Ecosystem.bat` or inspect `Get-NetTCPConnection -LocalPort 8000`. If owned by an elevated prompt, restart Windows.
6. **Daemon Dry-Run**: Check `DAEMON_DRY_RUN` in `.env`. When set to `1`, the daemon plans tasks and logs actions to `logs/daemon.jsonl` without dispatching external modifications.

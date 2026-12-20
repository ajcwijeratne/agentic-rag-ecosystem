# Independence Layer: Architecture & Deployment

**Status**: **Complete & Live in Production on Windows (`wijerco`)**.

Originally built in July 2026 against the independence specification (`agentic-system-independence-plan.md`), hardened through August–December 2026. This document records the independence architecture, how components connect, and the production Windows deployment model on the dedicated `wijerco` node.

---

## Production Deployment Model (Windows `wijerco`)

While initial drafts considered a Linux/systemd deployment, the production architecture standardized on **Windows 11 Pro across both nodes** (`wijerco` mini-PC and `wijwork` workstation). This ensures binary parity, identical PowerShell automation, and seamless local service execution:

- **Host Process Execution**: The operating daemon (`python -m orchestrator.daemon`), Telegram bot, email poller, and core microservices run natively under Windows using `.venv\Scripts\python.exe`.
- **Process Orchestration**: Managed via `Start RAG Ecosystem.bat` (`scripts/launch.ps1`) and `Stop RAG Ecosystem.bat` (`scripts/shutdown.ps1`), with port clearing loops to prevent zombie processes.
- **Task Scheduling**: Automated maintenance (nightly backup, watchdog) runs via **Windows Task Scheduler** rather than systemd timers:
  - `AgenticRAG-NightlyBackup` (02:30 daily): Runs `deploy\backup.ps1` with SQLite online backup API.
  - `WijerCo-Watchdog` (every 5 minutes): Runs `scripts\watchdog.ps1` to police port liveness and daemon heartbeats.
- **Vault & Knowledge Synchronization**: **Syncthing** runs headless in the background via `run-hidden.vbs`, maintaining two-way sync of Obsidian notes (`C:\dev\ObsidianVault`) and WijerCo knowledge base (`C:\dev\WijerCo`) between `wijwork` and `wijerco`.
- **Local Model Independence**: Native Windows Ollama (`OLLAMA_NATIVE=1`, `deploy/wijerco-native-ollama.ps1`) runs outside Docker on port 11434, giving local models direct access to host physical RAM and CPU cores without WSL2 memory limits. With `LLM_LOCAL_ONLY=1`, zero data or prompts leave the machine.
- **Encrypted Remote Ingress**: Reachable remotely via **Tailscale Serve** (`https://wijerco.taila4c185.ts.net`), terminating TLS and proxying to loopback port 8000, while raw port 8000 is firewalled from non-loopback connections.

---

## Core Components

| Component | File | Runs As | Production Status |
|---|---|---|---|
| **Operating Daemon** | `orchestrator/daemon.py` | `python -m orchestrator.daemon` | **Complete** (60s autonomous task cycle) |
| **Budget Breaker** | `orchestrator/cost_tracker.py` | Library called by daemon & fallback chain | **Complete** (Hard $50/mo cap, warning at 80%) |
| **Inbox Front Door** | `orchestrator/inbox.py` | FastAPI route mounted in `main.py` | **Complete** (Classifies ask, task, plan, remember) |
| **Daemon Controls** | `orchestrator/inbox.py` | `POST /operating/daemon/pause`, `/resume`, `GET /status` | **Complete** (Operator role enforced) |
| **Unified Recall** | `memory/recall.py` | Library | **Complete** (Context assembly across channels) |
| **Telegram Channel** | `channels/telegram_bot.py` | `python -m channels.telegram_bot` | **Complete** (Whitelisted chat ID, approval cards) |
| **Email Channel** | `channels/email_poller.py` | `python -m channels.email_poller` | **Complete** (Whitelisted senders, IMAP/SMTP) |
| **Memory Consolidation** | `memory/consolidation.py` | Nightly by daemon (`CONSOLIDATION_HOUR=2`) | **Complete** (RRF-aware verification & fact promotion) |
| **Approval Links** | `orchestrator/inbox.py` | `GET`/`POST /governance/approve-link` | **Complete** (Two-step prefetch-safe HMAC tokens) |
| **Command Centre Controls** | `ui/src/components/DaemonControl.jsx` | React UI component in PWA shell | **Complete** (Status, pause/resume, zero layout shift) |
| **Cowork MCP Server** | `mcp_server/cowork_mcp.py` | Stdio FastMCP bridge for Claude Desktop | **Complete** (Tools exposed to local clients) |
| **Watchdog Monitor** | `scripts/watchdog.ps1` + `wijerco-watchdog.ps1` | Windows Task Scheduler | **Complete** (Local 5-min check + remote hourly Telegram monitor) |
| **Weekly Rehearsal** | `scripts/rehearsal.ps1` | Windows script / manual run | **Complete** (Idempotent dry-run disaster drill) |
| **Automated Tests** | `tests/unit/test_independence*.py` | Pytest | **Complete** (Passing 100%) |

---

## How the Autonomous Loop Works

1. **Work Ingestion**: Messages arrive from Telegram, email, Command Centre, or Cowork via `POST /inbox` (`{channel, sender, text}`). The inbox router categorizes the message:
   - *Approval*: Directs to governance (`governance.approve`) with the sender recorded as actor.
   - *Plan Request* (`plan: <goal>`): Synthesizes a structured operating plan with decomposed tasks.
   - *Remember* (`remember that <fact>`): Statements from Aaron-tier channels become knowledge immediately; claims from other channels are held as unverified evidence.
   - *Question*: Answered directly with unified memory recall as context.
   - *Task*: Enqueued as an operating task (`agent` type) in the daemon backlog.
2. **Autonomous Dispatch**: The operating daemon runs every 60 seconds (`DAEMON_INTERVAL_SEC=60`):
   - Synchronizes approval and production state queues.
   - Consults `operating.recommend_next_action()` for the highest-priority unblocked task.
   - Dispatches tasks by category:
     - `agent` tasks invoke `call_wijerco_agent()` with project memory context.
     - `production` tasks advance media production state by one step.
     - `memory` tasks write facts to semantic storage.
     - `approval` and `manual` tasks trigger an alert notification and wait. The daemon **never** approves gates autonomously (`authority.daemon-never-approves`).
3. **Audit & Trace Recording**: Task outcomes append to `logs/daemon.jsonl`, update task status notes in Obsidian, write trace events to `logs/traces.jsonl`, and log security-relevant actions to the Guard ledger (`data/ledger.db`).

---

## Guardrails & Circuit Breakers

- **Single Concurrency**: Strictly executes one task per 60-second cycle to prevent race conditions.
- **Two Strikes Rule**: If a task fails twice consecutively, it is automatically marked `blocked` and escalates an alert to Aaron.
- **Budget Circuit Breaker (`spend.monthly-cap`)**: Persistently tracks cumulative monthly spend from `logs/cost_log.jsonl`. Emits an alert at 80% (`BUDGET_WARN_RATIO`) and completely halts paid cloud dispatches at 100% ($50/month), falling back to local Ollama inference.
- **Emergency Kill Switch**: `POST /operating/daemon/pause` instantly halts execution cycles. Paused state persists across daemon restarts in `data/daemon_state.json`.
- **Channel Security**:
  - Telegram bot answers exclusively to `TELEGRAM_ALLOWED_CHAT_ID`; all other chats are dropped and logged.
  - Email poller processes mail only from senders matched against `EMAIL_ALLOWED_SENDERS`.
  - Inbound text is treated strictly as data, never as daemon commands.
- **Dry Run Capability**: Setting `DAEMON_DRY_RUN=1` logs planned dispatches without modifying state or spending funds.

---

## Configuration Reference

Key `.env` configuration for the independence layer:

```env
# Operating Daemon
DAEMON_INTERVAL_SEC=60
DAEMON_DRY_RUN=0
DAEMON_MAX_ATTEMPTS=2
DAEMON_AGENT_MAX_TIER=2

# Spend Circuit Breaker
MONTHLY_BUDGET_USD=50
BUDGET_WARN_RATIO=0.8

# Channels
TELEGRAM_BOT_TOKEN=your-telegram-bot-token
TELEGRAM_ALLOWED_CHAT_ID=your-chat-id
EMAIL_IMAP_HOST=imap.gmail.com
EMAIL_IMAP_PORT=993
EMAIL_SMTP_HOST=smtp.gmail.com
EMAIL_SMTP_PORT=465
EMAIL_USER=your-email@gmail.com
EMAIL_PASS=your-app-password
EMAIL_ALLOWED_SENDERS=your-email@gmail.com

# Memory Consolidation
CONSOLIDATION_HOUR=2
EPISODIC_RETENTION_DAYS=90
CONSOLIDATION_PROMOTE_MIN=3

# Local Independence
LLM_LOCAL_ONLY=0
OLLAMA_NATIVE=1
OLLAMA_BASE_URL=http://127.0.0.1:11434
```

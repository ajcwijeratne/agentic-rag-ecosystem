# Command Centre API Endpoints Reference

This document is the authoritative specification for all API endpoints serving the Command Centre Progressive Web App (PWA) and connected clients as of December 2026.

---

## Architecture & Conventions

### Base URL & Environment Discovery
- **Dynamic Origin Resolution**: The PWA client does **not** hardcode `http://localhost:8000`. Base URL resolution is dynamic:
  ```js
  const STATIC_PREVIEW_PORTS = new Set(["5179", "5500", "5501"]);
  const DEFAULT_API = (window.location.protocol === "file:" || STATIC_PREVIEW_PORTS.has(window.location.port))
    ? "http://localhost:8000"
    : window.location.origin;
  const API = localStorage.getItem("cc_api_base") || DEFAULT_API;
  ```
  On desktop, laptop, and mobile devices connected via Tailscale Serve (`https://wijerco.taila4c185.ts.net`), API requests target the origin without CORS friction.

### Authentication & RBAC
- **API Key Injection**: The Command Centre automatically injects the stored credential (`cc_api_key`) as the `X-API-Key` HTTP header for all requests to the orchestrator.
- **One-Time Key Capture**: Visiting `.../command_centre.html?key=<KEY>` captures the key into `localStorage` and scrubs the query string immediately via `history.replaceState`.
- **WebSocket Auth**: For WebSocket connections (`/voice/ws`), the key is supplied as a query parameter (`?api_key=<KEY>`), which `common/security.py` accepts on WebSocket handshakes.
- **Role Hierarchy**: Endpoints enforce role checks via `common/rbac.py`:
  - `viewer` (read status & dashboards)
  - `operator` (interactive chats, voice asks, Today actions, task dispatch)
  - `admin` (destructive mutations, reindexing, uploads, cost reset, Google sync, operations)
  - *Loopback Note*: Loopback (`127.0.0.1`, `::1`) is unconditionally granted `admin` rank for local operator ergonomics.

### Sample Data Integrity (`markSample()`)
- **No Silent Seed Fallback**: Since Phase 0 (November 2026), the Command Centre never quietly substitutes mock data when an endpoint fails. If a route is unreachable or returns non-200, the view invokes `markSample(viewName)`, displaying a prominent status banner:
  > **Sample data, not live: \<View Name\>. The server did not answer.**

### Status Classes & Presentation
- Status badges use standard semantic classes:
  - `st-good` (pine green — OK, Current, Reviewed, Approved)
  - `st-warn` (gold — In Delivery, Draft, Pending, Stale)
  - `st-mute` (grey — Scheduled, Paused, Unverified)
  - `st-fail` (red — Failed, Down, Overdue, Blocked)

### Responsive 5-Job Navigation
The application is structured around 5 top-level jobs (desktop nav and phone bottom shell for screens ≤ 760px):
1. **Today**: Overview, Daily Planner, Daily Brief
2. **Ask**: Chat, Departments Dispatch
3. **Approve**: Governance Gate Queue, Self-Improvement Proposals
4. **Work**: Deliverables, Content Pipeline, Production Board, Media Library, Engagements, Sector Intel, Operating Plans, Outputs
5. **System**: Health & Cost, Quality Ops, Knowledge Base, Routing Inspector, Scheduled Runs, n8n Automations, Self-Improve Harness, Connections, Constitution & Guard Ledger

---

## 1. Job: Today

Backs Aaron's daily cockpit, planner, agenda, and personal Google Workspace sync.

### `GET /productivity/today`
Returns today's schedule, high-priority tasks from Obsidian Daily Planner (`01_Cadence/Daily`), and current focus items.
- **Role**: `operator`
- **Response**: `{"date": "2026-12-20", "schedule": [...], "tasks": [...], "notes": "..."}`

### `GET /productivity/overview`
High-level overview of active projects in `02_Projects/`, upcoming deadlines, and operational metrics.
- **Role**: `operator`
- **Response**: `{"projects": [...], "stats": {"active": 4, "tasks_due": 7}}`

### `POST /productivity/capture`
Appends a quick note or task to today's daily note or specified project note. Snapshots the note to `logs/vault_backups/` and appends an audit event to `logs/audit.jsonl`.
- **Role**: `admin`
- **Body**: `{"text": "Schedule curriculum review", "target": "daily"|"project", "project": "..."}`
- **Response**: `{"ok": true, "path": "01_Cadence/Daily/2026-12-20.md"}`

### `POST /productivity/task/update`
Updates task completion checkbox in Obsidian notes (`- [ ]` -> `- [x]`).
- **Role**: `admin`
- **Body**: `{"path": "01_Cadence/Daily/2026-12-20.md", "task_text": "Review draft", "done": true}`
- **Response**: `{"ok": true, "done": true}`

### `GET /operating/daily-brief`
The operating daemon's synthesized morning briefing: overnight tasks, priorities, and system state.
- **Role**: `operator`
- **Response**: `{"date": "2026-12-20", "summary": "...", "priorities": [...]}`

### `GET /records/today`
Consolidated personal records for today: meetings from Google Calendar, commitments owed/owed by others, and recent decisions.
- **Role**: `operator`
- **Response**:
  ```json
  {
    "date": "2026-12-20",
    "meetings": [{"id": "gcal:abc", "title": "Academic Board", "start_at": "10:00", "end_at": "11:00", "link": "..."}],
    "commitments": [{"record_id": "c:123", "title": "Send benchmark memo", "owner": "me", "due_at": "2026-12-20"}],
    "decisions": [{"record_id": "d:456", "title": "Approved course syllabus format"}]
  }
  ```

### `GET /records`
Query personal records store with optional filters.
- **Role**: `operator`
- **Parameters**: `?kind=meeting|commitment|decision&status=open|done|dismissed&limit=100`
- **Response**: `{"items": [...]}`

### `GET /records/counts`
Returns counts of active, pending, and overdue commitments and decisions.
- **Role**: `operator`
- **Response**: `{"commitments_open": 5, "commitments_due_today": 2, "decisions_count": 14}`

### `POST /records/{record_id}/status`
Marks a commitment or decision as done, dismissed, or reopened.
- **Role**: `operator` (Phone shell friendly)
- **Body**: `{"status": "done"|"dismissed"|"open"}`
- **Response**: `{"record_id": "c:123", "status": "done"}`

### `GET /google/status`
Connection state of personal Google Workspace link.
- **Role**: `operator`
- **Response**: `{"connected": true, "account": "aaron@...", "last_sync": "2026-12-20T05:30:00Z", "counts": {...}}`

### `POST /google/sync`
Runs an immediate sync of Google Calendar, Gmail, and Google Drive (`WijerCo` folder). Gated to prevent concurrent runs via internal lock.
- **Role**: `admin`
- **Response**: `{"calendar": {"new": 1, "changed": 0}, "gmail": {"new": 3}, "drive": {"written": 0}}`

---

## 2. Job: Ask

Direct chat, specialist agent dispatch, prompt assistance, and session management.

### `POST /query` and `POST /query/stream`
Central LangGraph RAG pipeline query entry point. Routes between local Ollama and cloud providers based on token threshold, complexity, and `LLM_LOCAL_ONLY`.
- **Role**: `operator`
- **Body**: `{"query": "What are our online retention drivers?", "session_id": "...", "force_model_key": null}`
- **Stream**: SSE delivering tokens and final structured metadata (`sources`, `citations`, `cost_usd`).

### `POST /hybrid` and `POST /hybrid/stream`
Multi-provider hybrid query routing through `orchestrator/multi_llm.py` and fallback chain.
- **Role**: `operator`
- **Body**: `{"query": "Draft executive summary", "system_prompt": "...", "model": "auto"}`

### `POST /wijerco` and `POST /wijerco/stream`
Direct dispatch to one of the 12 WijerCo departments and 62 specialist agents.
- **Role**: `operator`
- **Body**: `{"department": "research_intelligence", "subagent": "research-analyst", "query": "..."}`

### `GET /wijerco/roster`
Returns the complete workforce structure: 12 departments, specialist subagents, descriptions, and avatars.
- **Role**: `viewer`
- **Response**: `{"departments": [{"id": "research_intelligence", "name": "Research & Intelligence", "subagents": [...]}]}`

### `POST /classify`
Runs query classifier returning task type, confidence score (0..1), runner-up, and routing margin.
- **Role**: `operator`
- **Body**: `{"query": "Draft a contract agreement"}`
- **Response**: `{"task_type": "legal", "confidence": 0.89, "margin": 0.35, "runner_up": "governance"}`

### `POST /improve-prompt`
Prompt refinement assistant that restructures an informal query for high-accuracy agent execution.
- **Role**: `operator`
- **Body**: `{"prompt": "Tell me about student attrition"}`
- **Response**: `{"improved_prompt": "..."}`

### `GET /sessions`, `POST /sessions`, `DELETE /sessions/{session_id}`
SQLite session history management (`data/sessions.db`).
- **Role**: `operator`

### `POST /upload` and `DELETE /upload/{session_id}`
Uploads file attachments for in-context chat retrieval; clears uploaded attachments.
- **Role**: `admin` (upload), `operator` (clear)

---

## 3. Job: Approve

Human-in-the-loop governance: gate approvals, self-improvement review, Guard tool actions, and Google action holds.

### `GET /governance/pending`
Lists all tasks and productions waiting at an approval gate.
- **Role**: `operator`
- **Response**:
  ```json
  {
    "items": [
      {
        "gate": "client_sensitive",
        "target_id": "deliverable:retention-benchmark",
        "title": "Online retention benchmark briefing",
        "created_at": "2026-12-20T04:15:00Z",
        "detail": "Ready for final PDF rendering and handoff"
      }
    ]
  }
  ```

### `GET /governance/approvals`
Audit history of approved and rejected gates.
- **Role**: `operator`
- **Response**: `{"items": [{"gate": "public_claim", "target_id": "...", "decision": "approve", "actor": "Aaron", "decided_at": "..."}]}`

### `POST /governance/approve`
Approves or rejects a gated item.
- **Role**: `admin`
- **Body**: `{"gate": "client_sensitive", "target_id": "...", "decision": "approve"|"reject", "actor": "Aaron", "note": "Approved"}`
- **Response**: `{"ok": true, "status": "approved"}`

### `GET /governance/approve-link`
Safe confirmation form for one-click email approval links (signed HMAC token).
- **Role**: Validated single-use token or `operator`
- **GET**: Returns clean HTML review screen (safe against email prefetchers).
- **POST**: Validates nonce and executes decision.

### `GET /guard/actions` and `GET /guard/actions/{action_id}`
Tool calls placed in the `approve` tier by `constitution/tools.yaml` awaiting Aaron's confirmation.
- **Role**: `operator`
- **Response**: `{"items": [{"action_id": "act-123", "tool": "sync_operating_plan_to_obsidian", "status": "proposed", "tier": "approve", "display": "..."}]}`

### `GET /harness/proposals`
Self-improvement code/prompt mutation proposals generated by `harness/loop.py`.
- **Role**: `operator`
- **Parameters**: `?status=pending|accepted|rejected`

### `POST /harness/proposals/{pid}/accept` and `POST /harness/proposals/{pid}/reject`
Accepts or rejects a self-improvement proposal. The Guard blocks any proposal targeting protected constitutional paths.
- **Role**: `admin`

### `GET /google/actions`
Proposed Google actions (unsent drafts, tentative calendar holds).
- **Role**: `operator`
- **Response**: `{"items": [{"action_id": "ga-1", "kind": "draft", "status": "proposed", "detail": {...}}]}`

### `POST /google/actions/draft` and `POST /google/actions/hold`
Proposes a new Gmail draft or tentative calendar hold. Action sits in `proposed` state until approved.
- **Role**: `admin`

---

## 4. Job: Work

Production boards, client deliverables, writing pipeline, media moments, and real-time document drafting.

### Deliverables
Managed under `07_Command_Centre/Deliverables/` and `data/media.db`:
- `GET /deliverables`: Flat list of reviewed deliverable notes.
- `POST /deliverables`: Initialize new deliverable draft.
- `GET /deliverables/types`: Available format templates (`pdf_briefing`, `executive_memo`, `strategy_deck`).
- `GET /deliverables/{did}`: Full deliverable note, markdown body, versions, and current stage.
- `POST /deliverables/{did}/action`: Run specialist assistance (`summary`, `quality`, `evidence`).
- `POST /deliverables/{did}/run`: Advance drafting stage (`idea` -> `brief` -> `research` -> `outline` -> `draft` -> `render` -> `review`).
- `POST /deliverables/{did}/render`: Trigger headless document rendering into DOCX or PDF with embedded fonts.
- `GET /deliverables/{did}/file/{version}`: Download compiled document file (`?fmt=docx|pdf`).
- `POST /deliverables/{did}/request-approval`: Move deliverable to `review` and queue `client_sensitive` gate.
- `POST /deliverables/{did}/archive`: Move deliverable to `_archive/`.

### Content Pipeline
Backs the writing Kanban board (`04_Content/`):
- `GET /content/pipeline`: Columns object: `{"Ideas": [...], "Drafts": [...], "Editing": [...], "Ready": [...], "Published": [...]}`.
- `POST /content/action`: Executes stage action (`brief`, `evidence`, `draft`, `voice`, `review`, `publish`). Appends output to file and moves file between stage folders.
- `POST /content/ideas`: Creates a new card and markdown file in `00_Ideas/`.
- `POST /content/ideas/from-intel`: Synthesizes content ideas from TEQSA/QILT sector feed.
- `POST /content/assist`: Runs inline draft improvements (`improve_hook`, `voice_check`, `resolve_gaps`).

### Production Board & Media Library
- `GET /production/board`: Media productions grouped by lifecycle state.
- `GET /production/{production_id}`: Detail of media production.
- `POST /production`: Create media production record.
- `POST /production/{production_id}/advance`: Advance state machine.
- `POST /production/{production_id}/action`: Execute tool action on production.
- `GET /assets`: Query media asset catalog.
- `GET /assets/{asset_id}/moments`: Retrieve speech/visual moments from ingested asset.
- `GET /asset-collections`: Media asset collections.

### Engagements & Sector Intel
- `GET /engagements`: Client engagements, active leads, milestones, and percent completion.
- `GET /intel/feed`: Sector intelligence feed from regulatory and market monitoring.
- `GET /sector/dataset`: Benchmark metrics across Australian higher education institutions.
- `POST /sector/briefing`: Generate executive sector intelligence memo.

### Operating Plans
- `GET /operating/plans`: List operating plans.
- `POST /operating/plans/generate`: Auto-generate structured multi-task operating plan.
- `POST /operating/plans/{plan_id}/activate`: Activate plan for daemon execution.
- `POST /operating/plans/{plan_id}/cancel`: Cancel plan.
- `POST /operating/plans/{plan_id}/sync-obsidian`: Mirror plan tasks into vault project files.

### Real-Time Document Outputs (`orchestrator/outputs.py`)
Side-pane real-time document drafting:
- `POST /outputs/detect`: Checks if text contains drafting intent (`"Draft a brief on..."`).
- `POST /outputs/draft`: Spawns background document drafting job.
- `GET /outputs`: Recent document drafts.
- `GET /outputs/{oid}`: Document body, metadata, vault path, and `obsidian_uri`.
- `GET /outputs/{oid}/stream`: SSE stream delivering live drafting delta events (`doc_delta`).
- `PUT /outputs/{oid}`: Save manual edit (admin; returns 409 if currently drafting).
- `POST /outputs/{oid}/stop`: Stop drafting job gracefully.
- `GET /outputs/{oid}/download`: Download raw Markdown file.

---

## 5. Job: System

System observability, constitutional ledger, health, knowledge base, schedules, voice, and push.

### Status Summary & Health
- `GET /status/summary`: Unified low-latency status check for small screens and topbar.
  - Checks health, daemon state, voice engines, spend today, queue counts, and drafting count.
  - **Timeout**: `CHECK_TIMEOUT_S = 8.0` (each check guarded with independent deadline).
  - **Local-Only Field**: Reports top-level `local_only: bool` and `local_model: string`.
- `GET /health`: Core orchestrator health probe.
- `GET /health/deep`: Deep dependency probe (Qdrant, Ollama, FastMCP agents).
- `GET /cost` & `GET /usage/monthly`: Token spend and budget tracking.
- `DELETE /cost`: Reset cost ledger (admin).
- `GET /ops/me`: Returns resolved RBAC role for caller (`viewer`, `operator`, `admin`).
- `GET /ops/status`: Comprehensive operational runtime diagnostic report.

### Constitution & Guard Ledger
- `GET /constitution`: Constitution summary (version, in-force rules, test bindings, gap analysis).
- `GET /guard/tools`: All visible tools with authority tiers (`act`, `approve`, `human`) and unplaced flags.
- `GET /ledger`: Complete auditable Guard decisions ledger (`?kind=&rule=&limit=100`).

### Knowledge Base & Memory
- `GET /kb/overview`: Live Qdrant vector corpus stats (docs, chunks, last indexed, freshness).
- `GET /kb/source/{name}`: Drill-down into files and chunk distribution for one source folder.
- `POST /kb/reindex`: Incremental indexer trigger (`{"target": "vault"|"wijerco"}`).
  - Returns delta stats: `{"chunks_embedded": 4, "chunks_unchanged": 3400, "chunks_removed": 0, "status": "ok"}`.
- `GET /kb/quality` & `POST /kb/quality/run`: Ground-truth recall@k evaluation.
- `GET /kb/misses`: Log of recent queries that failed retrieval score thresholds.
- `GET /memory/overview`: Grouped long-term facts (`g`).
- `GET /memory`: Semantic vector search in memory store (`?q=`).

### Routing & Observability
- `GET /trace/recent`: Recent query traces for Routing page (query, department, model, ms, cost).
- `GET /traces`: Tail of full per-request JSONL execution traces (`logs/traces.jsonl`).
- `GET /routing-decisions`: Scored classification decisions log (`logs/routing_decisions.jsonl`).

### Schedules & Automations
- `GET /schedule/list`: Live schedule registry reading daemon loops, n8n active crons, and Windows Task Scheduler tasks.
- `GET /n8n/health` & `GET /n8n/tools`: n8n server connectivity and tool catalog.
- `POST /n8n/call`: Execute an n8n workflow tool.

### Connections (Google & Web Push)
- `GET /push/status`: Push notification library status, subscribed devices, VAPID public key.
- `POST /push/subscribe`: Subscribe browser push endpoint.
- `POST /push/unsubscribe`: Unsubscribe push endpoint.
- `POST /push/test`: Dispatch test notification to subscribed devices.

### Voice & Speech Telemetry
- `GET /voice/engines`: Supported speech recognition engines (Whisper, VOSK, Hybrid) and VAD backends.
- `GET /voice/metrics`: Real-time turn latency telemetry medians.
- `POST /voice/tts`: Synthesize speech (local Kokoro ONNX or ElevenLabs). Returns audio stream (`audio/wav`).
- `GET /voice/tts/status`: Active TTS engine and measured Real-Time Factor (RTF).
- `WS /voice/ws`: Live full-duplex WebSocket audio streaming (`?api_key=`). Supports VAD, partial VOSK hypotheses, final Whisper text, and spoken answer streaming.

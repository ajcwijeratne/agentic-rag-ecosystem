# Agentic RAG Ecosystem

The versioned WijerCo workforce is in [`workforce/`](workforce/README.md): one orchestrator, 12 departments, 62 specialists, and 118 generated role/capability skills. Institutional-readiness and operating roadmaps are in [`docs/`](docs/).

A fully autonomous, product-grade agentic Retrieval-Augmented Generation ecosystem operating on Windows (`wijerco` mini-PC production node + `wijwork` workstation). A FastAPI orchestrator coordinates a 62-agent workforce, hybrid RAG (Qdrant vector search + BM25 keyword search + ONNX/Cross-Encoder reranking + incremental indexing), multi-provider LLM routing with strict local-only independence (`LLM_LOCAL_ONLY=1`, `OLLAMA_NATIVE=1`), constitutional governance & Guard ledger (`constitution/`, `GET /ledger`), Google Workspace sync, always-on operating daemon, and an offline 5-job Command Centre Progressive Web App (PWA).

---

## Architecture (Dec 2026)

```
                       ┌────────────────────────────────────────────────────────┐
                       │               Command Centre PWA (Port 8000)          │
                       │   Offline esbuild React bundle · 5 Jobs · Radial Voice │
                       └───────────────────────────┬────────────────────────────┘
                                                   │ HTTP / SSE / WS (/voice/ws)
                                                   ▼
┌────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│                                   FASTAPI ORCHESTRATOR (Port 8000)                                     │
│                                                                                                        │
│  ┌───────────────────────┐   ┌───────────────────────────┐   ┌──────────────────────────────────────┐  │
│  │  Constitution & Guard │   │    Multi-Provider LLM     │   │          Operating Daemon            │  │
│  │  - 3 Tiers (Act/Appr/ │   │  - Registry & Policy      │   │  - 60s autonomous task cycle         │  │
│  │    Human)             │   │  - Fallback Chain         │   │  - Budget breaker ($50/mo cap)       │  │
│  │  - Privacy Scopes     │   │  - Local-Only Mode        │   │  - Nightly memory consolidation      │  │
│  │  - Claim-Action Check │   │  - Anthropic / OpenAI /   │   │  - Google Sync (Cal/Mail/Drive)      │  │
│  │  - Ledger (ledger.db) │   │    Google / DeepSeek /    │   │  - Weekly report generation          │  │
│  │  - /ledger, /guard/*  │   │    Native Ollama (11434)  │   │  - Gated action triggers             │  │
│  └───────────────────────┘   └───────────────────────────┘   └──────────────────────────────────────┘  │
│                                            │                                                           │
│  ┌─────────────────────────────────────────┴─────────────────────────────────────────────────────────┐  │
│  │                                  LangGraph Hybrid RAG Pipeline                                    │  │
│  │  Dense Qdrant Vector (6333) + Lexical BM25 + Reciprocal Rank Fusion + ONNX Cross-Encoder Reranker  │  │
│  └─────────────────────────────────────────┬─────────────────────────────────────────────────────────┘  │
└────────────────────────────────────────────┼───────────────────────────────────────────────────────────┘
                                             │
               ┌─────────────────────────────┼─────────────────────────────┐
               ▼                             ▼                             ▼
   ┌───────────────────────┐   ┌───────────────────────────┐   ┌───────────────────────────┐
   │ FastMCP Sub-Agents    │   │ Specialized Media & Voice │   │ Storage & Ingestion       │
   │ - Local Data (8001)   │   │ - Voice Service (8009)    │   │ - Obsidian Vault Sync     │
   │ - Search Agent (8002) │   │   (VAD + Whisper + VOSK)  │   │   (Syncthing two-way)     │
   │ - Cloud Agent (8003)  │   │ - Kokoro TTS / ElevenLabs │   │ - Incremental Indexer     │
   │ - Notifier (8004)     │   │ - Media Pipeline (8008)   │   │   (8005, delta hashing)   │
   │ - SearXNG Web (8080)  │   │ - Screen Awareness        │   │ - Qdrant Vector DB (6333) │
   └───────────────────────┘   └───────────────────────────┘   └───────────────────────────┘
```

---

## Core Capabilities

### 1. Hybrid RAG & Incremental Indexing
- **Dense & Lexical Fusion**: Parallel retrieval combining dense semantic embeddings (`nomic-embed-text` via Qdrant) and in-memory BM25 lexical search across collections (`obsidian_vault`, `wijerco_knowledge`, `uploaded_docs`), fused via Reciprocal Rank Fusion (RRF).
- **Two-Stage Reranking**: Candidate passages are reranked using an in-process Cross-Encoder / ONNX model (`cross-encoder/ms-marco-MiniLM-L-6-v2`) without requiring external PyTorch overhead.
- **Incremental Indexer (`rag/indexer.py`)**: Uses file mtime and SHA-256 chunk delta hashing to embed only new or modified sections in batches. Tracks lifecycle deltas (`chunks_embedded`, `chunks_unchanged`, `chunks_removed`), skips archive directories, and supports automated scheduled runs.
- **Unified Provenance Schema (`rag/schema.py`)**: Every chunk preserves `chunk_id`, `file`, `section`, `collection`, `modified_at`, `score`, and `retrieval_mode` (dense, bm25, rrf, rerank) through context assembly to final citations (`[1]`, `[2]`).

### 2. Multi-Provider LLM Architecture & Local Independence
- **LLM Registry (`orchestrator/llm_registry.py`)**: Unified model catalog spanning Anthropic (Claude 3.5 Sonnet / 3 Opus / Haiku), OpenAI (GPT-4o, o1, o3-mini), Google (Gemini 2.5/3.7 Flash, Pro), DeepSeek (R1, V3), and local Ollama models.
- **Job-Based Model Policy (`orchestrator/model_policy.py`)**: Automatically matches tasks to cost/capability tiers—fast budget models for drafting and production stages, premium models for client deliverables and quality review.
- **Local-Only Mode (`LLM_LOCAL_ONLY=1`)**: When enabled, the model router and fallback chain completely isolate the ecosystem from cloud APIs. Prompts, documents, and tool turns stay strictly local, routing to Ollama.
- **Native Windows Ollama (`OLLAMA_NATIVE=1`)**: Supports running Ollama directly as a Windows host process (`deploy/wijerco-native-ollama.ps1`), eliminating Docker desktop WSL2 memory constraints on 16 GB machines.
- **Spend Circuit Breaker (`orchestrator/cost_tracker.py`)**: Enforces `spend.monthly-cap` (hard US$50/month ceiling). Automatically issues early warnings at 80% and blocks paid cloud dispatches at 100%, falling back to local models.

### 3. Constitutional Governance & The Guard
- **The Constitution (`constitution/CONSTITUTION.md`, `rules.yaml`, `tools.yaml`)**: Adopted December 2026. Codifies 7 Articles: Identity, Authority, Data, Spend, Memory, Conduct, and Change. Every single rule is verified by automated unit tests in `tests/unit/test_constitution.py`.
- **The Guard (`orchestrator/guard.py`)**: In-process policy enforcer acting as an immutable gatekeeper:
  - **3 Authority Tiers**:
    - `act`: Automated operations (read-only search, summarisation, drafting, memory reading).
    - `approve`: High-impact actions queued for human sign-off (external publishing, client deliverables, monetary spend, Google holds/drafts).
    - `human`: Strictly human-only decisions (grading, academic governance, legal/financial commitments).
  - **Conduct Boundary (`conduct.never-claim-action`)**: Scans all agent answers (chat, Telegram, spoken voice turns) for unverified claims of completed external actions; automatically appends explicit factual corrections if an unperformed action was claimed.
  - **Unified Ledger (`data/ledger.db`, `GET /ledger`)**: Auditable, append-only SQLite ledger logging every tool authorization, privacy scope evaluation, gate approval, and memory write.
  - **Self-Protection (`change.only-aaron-amends`)**: Hard-blocks automated agents and self-improvement loops from modifying `constitution/`, `orchestrator/guard.py`, `common/rbac.py`, and `common/security.py`.

### 4. 62-Specialist Workforce (`workforce/`)
- Structured departmental hierarchy covering 12 operational disciplines: Executive Leadership, Academic Quality & Compliance, Curriculum & Learning Design, Research & Intelligence, Marketing & Growth, Sales & Partnerships, Technology & Platforms, Financial Strategy, People & Culture, Support & Success, Operations, and Governance.
- Versioned subagent prompt definitions, capability bounds, and decision-rights matrices (`workforce/AGENTS/DECISION-RIGHTS.md`).

### 5. Command Centre PWA (Offline 5-Job Cockpit)
- **Zero-CDN Offline PWA**: Built with `ui/build.mjs` and `esbuild` into a self-contained bundle (`ui/dist/command_centre.bundle.js` + `ui/dist/command_centre.css`). Contains zero external CDN script or stylesheet dependencies, ensuring instant, offline-capable loading.
- **5 Operating Jobs**:
  1. **Today**: Overview, Daily Planner, Google Calendar/Gmail/Drive synchronization, and Daily Brief.
  2. **Ask**: Direct multi-turn Chat with model picker and Department specialist dispatch.
  3. **Approve**: Queue for 8 governance gates (`public_claim`, `generated_image`, `client_sensitive`, `paid_job`, `external_publish`, `clone_output`, `google_action`, `tool_call`) and self-improvement proposals.
  4. **Work**: Deliverables library (DOCX/PDF generation), Content Pipeline (Kanban writing board), Production board, Media library, Engagements, Sector Intel, and Operating Plans.
  5. **System**: Health & Cost, Quality Ops, Knowledge Base status & reindexing, Routing Inspector, Scheduled Runs, n8n automations, Self-Improve harness, Connections, and Constitution & Guard Ledger inspector.
- **Responsive Shell**: Seamlessly transitions between wide desktop workstation views and mobile Phone Shell layout (screens ≤ 760px).
- **Radial Voice Cockpit (`ui/apex_voice.js`)**: Hands-free voice assistant ("Hey Apex") with Silero/WebRTC/Energy VAD, live VOSK partial streaming, Whisper final transcription, barge-in interruption, and Kokoro ONNX local neural speech synthesis.

### 6. Personal Google Workspace Integration
- **Sync Engine (`orchestrator/google_sync.py`, `google_link.py`)**: Periodic or on-demand synchronization of Google Calendar events and Gmail inbox/sent messages (last 3 days) into the local SQLite records store (`data/records.db`).
- **Commitment & Decision Extraction**: LLM extraction pipeline identifying explicit personal commitments and decisions from non-bulk emails.
- **Google Drive Mirroring**: Monitored sync of the dedicated `WijerCo` Google Drive folder into the Obsidian vault knowledge base.
- **Drafts-Only Safety (`authority.google-drafts-only`)**: Google actions are strictly confined to creating un-sent Gmail drafts and tentative calendar holds; the system possesses no ability to dispatch live external emails or meeting invites.

---

## Service Map

| Service | Port | Protocol | Description |
|---|---|---|---|
| **Orchestrator** | 8000 | HTTP / WS | FastAPI central command, `/query`, `/hybrid`, `/ledger`, `/status/summary`, PWA `/app` |
| **Local Data Agent** | 8001 | HTTP / MCP | Obsidian vault + Qdrant dense retrieval subagent |
| **Search Agent** | 8002 | HTTP / MCP | SearXNG / Tavily web intelligence subagent |
| **Cloud Agent** | 8003 | HTTP / MCP | Cloud storage (GCS / AWS S3) retrieval subagent |
| **Notifier** | 8004 | HTTP | Apprise multi-channel alerts (Telegram, Email, Desktop) |
| **Indexer** | 8005 | HTTP | Incremental vault & knowledge base embedding pipeline |
| **Retriever** | 8006 | HTTP | Direct hybrid vector + BM25 search service |
| **Whisper** | 8007 | HTTP | Standalone audio-to-markdown transcription service |
| **Video Pipeline** | 8008 | HTTP | FFmpeg and MoviePy video processing service |
| **Voice Service** | 8009 | HTTP / WS | Real-time VAD, VOSK streaming, Whisper, Kokoro TTS, and live WebSocket |
| **Qdrant** | 6333 | HTTP / gRPC | Distributed vector store (dashboard at `/dashboard`) |
| **Ollama** | 11434 | HTTP | Local LLM inference server (native Windows or containerized) |
| **n8n** | 5678 | HTTP | Workflow automation and scheduled background triggers |
| **SearXNG** | 8080 | HTTP | Self-hosted privacy-focused metasearch engine |
| **GPU Workers** *(optional)* | 8020 / 7860 | HTTP | XTTS voice cloning & MuseTalk / SadTalker avatar animation |

---

## Quick Start (Windows Production)

### Prerequisites
- Windows 10/11 Pro (64-bit)
- Python 3.11+
- Docker Desktop (with WSL2 backend)
- Tailscale (for secure mesh network access between `wijerco` and `wijwork`)
- `ffmpeg` (for media pipelines)

### 1. Boot the Entire Stack
The repository includes dedicated Windows double-click batch scripts that manage environment initialization, Docker dependencies, Ollama model verification, port sanitization, and service startup:

- **Launch Everything**: Double-click [`Start RAG Ecosystem.bat`](Start RAG Ecosystem.bat) (runs `scripts\launch.ps1` with execution policy bypassed).
  - Starts Docker engine and services (Qdrant, n8n, SearXNG, containerized Ollama if not native).
  - Verifies or starts native Windows Ollama if `OLLAMA_NATIVE=1`.
  - Ensures required models are pulled (`llama3`, `nomic-embed-text`, etc.).
  - Clears stale port holders (8000–8009) to prevent zombie processes.
  - Starts the 8 core Python services in background hidden windows.
  - Starts the operating daemon and channel bots (`scripts\start_channels.ps1`).
  - Opens the Command Centre PWA in Edge/Chrome application mode.
- **Graceful Shutdown**: Double-click [`Stop RAG Ecosystem.bat`](Stop RAG Ecosystem.bat) (runs `scripts\shutdown.ps1` to stop Python processes and take down Docker containers).

### 2. Manual CLI Verification
To verify the system status from PowerShell:
```powershell
# Activate the virtual environment
.\.venv\Scripts\Activate.ps1

# Check deep health across all services
Invoke-RestMethod http://localhost:8000/health/deep | ConvertTo-Json -Depth 4

# View summary status
Invoke-RestMethod http://localhost:8000/status/summary | ConvertTo-Json -Depth 4
```

---

## Project Structure

```
agentic-rag-ecosystem/
├── docker-compose.yml              # Container infrastructure: Qdrant, Ollama, n8n, SearXNG
├── requirements.txt                # Production Python dependencies
├── requirements-dev.txt            # Dev & test dependencies (pytest, respx, freezegun)
├── pyproject.toml                  # Pytest and coverage configuration
├── .gitleaks.toml                  # Secret scanning rules and allowlists
├── .pre-commit-config.yaml         # Pre-commit git hooks
├── Start RAG Ecosystem.bat         # One-click Windows ecosystem launcher
├── Stop RAG Ecosystem.bat          # One-click Windows ecosystem shutdown
│
├── orchestrator/                   # Core FastAPI orchestrator & LangGraph state machine
│   ├── main.py                     # FastAPI application entry point & router aggregation
│   ├── graph.py                    # LangGraph state graph & retrieval nodes
│   ├── guard.py                    # Constitutional Guard, authority checks & ledger
│   ├── constitution.py             # Constitution loader & vault mirroring
│   ├── daemon.py                   # Autonomous operating daemon & background cycle
│   ├── llm_registry.py             # Multi-provider LLM registry & local-only resolver
│   ├── model_policy.py             # Task-to-model tier assignment policy
│   ├── fallback_chain.py           # Provider fallback & spend budget breaker
│   ├── classifier.py               # Scored task classifier & confidence estimator
│   ├── context_assembler.py        # Context deduplication, diversity, & citation rendering
│   ├── dashboard.py                # Dashboard API facade (re-exports domain routes)
│   ├── dashboard_routes/           # Decomposed dashboard routes (vault, content, kb, today)
│   ├── deliverables.py             # Document deliverables drafting & rendering engine
│   ├── outputs.py                  # Real-time document drafting engine & SSE stream
│   ├── google_sync.py              # Personal Google Calendar & Gmail synchronization
│   ├── google_actions.py           # Gated draft/hold proposal execution
│   ├── records.py                  # SQLite unified records store (calendar, mail, commitments)
│   ├── records_api.py              # REST API for records, Google link, and push
│   ├── voice.py                    # Orchestrator voice router, WebSocket, & commands
│   ├── voice_tts.py                # Text-to-speech synthesis router (Kokoro/ElevenLabs)
│   ├── status_summary.py           # Low-latency status collector for small screens
│   ├── schedule_registry.py        # Unified scheduler reader (daemon, n8n, Task Scheduler)
│   ├── weekly_report.py            # Automated weekly operational report generator
│   └── trace.py                    # Per-request execution telemetry & trace logger
│
├── constitution/                   # Constitutional rules & tool authority tables
│   ├── CONSTITUTION.md             # Readable constitution text (Aaron & human review)
│   ├── rules.yaml                  # Structured constitution rules, enforcers, & test bindings
│   └── tools.yaml                  # Authority tier classification for all available tools
│
├── common/                         # Cross-cutting foundational modules
│   ├── security.py                 # Loopback trust, API key gates, path confinement & audit log
│   ├── rbac.py                     # 3-tier Role-Based Access Control (viewer, operator, admin)
│   ├── health.py                   # Deep health probing & dependency check aggregation
│   ├── retry.py                    # Tenacity-backed async retry decorators
│   └── startup.py                  # Startup dependency validation & fail-fast checks
│
├── rag/                            # Retrieval-Augmented Generation subsystem
│   ├── schema.py                   # Provenance-carrying Chunk dataclass
│   ├── retriever.py                # Direct hybrid vector + BM25 + ONNX reranker service
│   ├── indexer.py                  # Incremental vault & knowledge base indexing pipeline
│   ├── embedder.py                 # Embedding generation (nomic-embed-text / Ollama)
│   ├── reranker.py                 # Cross-encoder reranking models & ONNX inference
│   ├── media_index.py              # Media asset indexing & moment search
│   └── visual_embedder.py          # Multimodal CLIP visual embeddings
│
├── memory/                         # Cognitive memory & long-term retention
│   ├── memory_store.py             # Semantic memory storage via Qdrant
│   ├── memory_agent.py             # Candidate fact extraction & evidence recording
│   ├── recall.py                   # Unified context recall across conversations
│   └── consolidation.py            # Nightly episodic memory consolidation & verification
│
├── workforce/                      # WijerCo organizational workforce definition
│   ├── README.md                   # Workforce structure, departments, and roster
│   ├── AGENTS/                     # Department agent definitions and decision rights
│   └── SKILLS/                     # 118 generated specialist capability skills
│
├── ui/                             # 5-Job Command Centre Progressive Web App (PWA)
│   ├── package.json                # Local build tooling (esbuild, React 18)
│   ├── build.mjs                   # Fast esbuild bundle script (zero public CDN dependency)
│   ├── command_centre.html         # Lean PWA container page
│   ├── apex_voice.js               # Radial voice cockpit, VAD, WebSocket client & audio
│   ├── apex_outputs.js             # Document drafting side-pane & stream renderer
│   ├── sw.js                       # Service worker caching app shell for offline resilience
│   ├── manifest.webmanifest        # PWA application manifest
│   ├── dist/                       # Compiled production assets (bundle.js, bundle.css)
│   └── src/                        # Modular React frontend source components and views
│
├── agents/                         # Standalone FastMCP micro-agents
│   ├── local_data_agent.py         # Local data subagent (Obsidian vault + Qdrant)
│   ├── search_agent.py             # Web intelligence subagent (SearXNG / Tavily)
│   └── cloud_agent.py              # Cloud storage subagent (GCS / AWS S3)
│
├── media/                          # Media generation, transcription & voice pipelines
│   ├── voice_service.py            # Real-time voice service (port 8009)
│   ├── asr.py                      # Unified Whisper / VOSK / Hybrid recognition engine
│   ├── vad.py                      # Neural Voice Activity Detection (Silero / WebRTC)
│   ├── vosk_engine.py              # Offline streaming VOSK recognizer
│   ├── whisper_pipeline.py         # Faster-Whisper utterance transcription
│   ├── video_pipeline.py           # FFmpeg / MoviePy video operations
│   ├── tts.py                      # Local Kokoro ONNX neural speech synthesis
│   ├── screen.py                   # Read-only screen awareness & window context
│   └── render.py                   # Automated video rendering & composition
│
├── channels/                       # Inbound & outbound communication channels
│   ├── telegram_bot.py             # Long-polling Telegram interface (commands & approvals)
│   └── email_poller.py             # IMAP/SMTP personal email polling & notification bridge
│
├── harness/                        # Evaluation, verification & self-improvement harness
│   ├── eval_suite.py               # Benchmark task runner & scoring judges
│   ├── golden.py                   # Golden question-and-answer test dataset
│   ├── recall_set.py               # Ground-truth retrieval recall test suite
│   ├── loop.py                     # Self-improvement proposal evaluation cycle
│   └── store.py                    # Proposal persistence and constitutional mutation gates
│
├── sector-intel/                   # Higher education sector intelligence data pipeline
│   ├── src/                        # Higher Education Data (DoE / QILT) ingestion pipeline
│   └── data/published/             # Clean validated sector benchmarking datasets
│
├── gpu_workers/                    # Optional remote self-hosted GPU media workers
│   ├── voice_worker.py             # XTTS voice cloning worker
│   ├── avatar_worker.py            # SadTalker / MuseTalk video avatar synthesis
│   └── musetalk_worker.py          # Real-time lip-synchronization worker
│
├── mcp_server/                     # Model Context Protocol stdio bridges
│   └── cowork_mcp.py               # FastMCP bridge exposing ecosystem tools to Claude Desktop
│
├── publishers/                     # External publication and content distribution
│   ├── youtube.py                  # Authenticated YouTube API video publisher
│   └── linkedin.py                 # LinkedIn professional publishing bridge
│
├── notifications/                  # Central notification dispatcher
│   └── notifier.py                 # Apprise-powered multi-channel alert engine
│
├── deploy/                         # Production Windows scripts & setup runbooks
│   ├── backup.ps1                  # Hardened nightly backup (SQLite online API + Qdrant)
│   ├── restore_drill.ps1           # Automated backup verification & restoration drill
│   ├── wijerco-native-ollama.ps1   # Native Windows Ollama deployment & model migration
│   ├── wijerco-vault-sync.bat      # Syncthing vault two-way pairing between nodes
│   └── wijerco-backup-kb-setup.bat # Syncthing knowledge base sync & scheduled backup task
│
├── scripts/                        # Operational management and automation scripts
│   ├── launch.ps1                  # Master ecosystem bootstrap and service coordinator
│   ├── shutdown.ps1                # Clean multi-service termination script
│   ├── start_all.ps1               # Core Python microservices starter with port clearing
│   ├── stop_all.ps1                # Python service termination by PID and port inspection
│   ├── start_channels.ps1          # Background daemon and channel bot launcher
│   ├── watchdog.ps1                # Local scheduled service health monitor (5-min interval)
│   ├── rehearsal.ps1               # Weekly operational disaster recovery rehearsal
│   └── tune_router.py              # Offline routing classifier parameter tuning script
│
└── tests/                          # Automated pytest test suites
    ├── conftest.py                 # Test fixtures, mock services, and environment harnesses
    ├── unit/                       # Unit tests (security, constitution, RAG, voice, daemon)
    └── eval/                       # Retrieval recall and golden answer evaluation tests
```

---

## Operating Roadmap & Status

| Phase | Milestone | Shipped Scope | Status |
|---|---|---|---|
| **Phase 1** | Foundation | Docker stack, FastAPI orchestrator, 3 FastMCP agents, Apprise notifications | **Complete** |
| **Phase 2** | Agentic RAG | Hybrid RAG, BM25 + Qdrant RRF fusion, Cross-Encoder reranker, LangGraph state machine | **Complete** |
| **Phase 3** | Media & Content Studio | Whisper transcription, video pipeline, Content Studio Kanban, media library & moments | **Complete** |
| **Phase 4** | Autonomous Operating Layer | Operating daemon (60s cycle), task state, budget breaker ($50/mo), memory consolidation | **Complete** |
| **Phase 5** | Product-Grade Deployment | Hardened RBAC, SQLite online backup, restore drill, Windows watchdog, pre-commit gitleaks | **Complete** |
| **Phase 0** | Data Integrity (Nov 2026) | Sample data explicitly marked (`markSample()`), incremental indexer, real DoE/QILT sector intel | **Complete** |
| **Phase 2** | Records & Personal Sync (Nov 2026) | Personal Google Calendar/Gmail/Drive sync, commitments extraction, Today view | **Complete** |
| **Phase 3** | 5-Job Cockpit & Audio (Dec 2026) | 5 Jobs (Today, Ask, Approve, Work, System), esbuild offline bundle, Radial voice, Kokoro TTS | **Complete** |
| **Phase 4** | Agent Quality & Workforce (Dec 2026) | 62-agent workforce, job-based model policy, pre-approval QA gates, weekly report | **Complete** |
| **Constitution** | Governance & Guard (Dec 2026) | Version 2 Constitution (7 Articles), Guard authority engine, append-only SQLite ledger | **Complete** |

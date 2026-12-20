# Integrated Phase Roadmap

**Status**: **Phases 1–5 Complete in Code (with November–December 2026 Hardening, Phases 0–4 & Constitution Phases A–C Shipped)**.

This is the canonical roadmap of the Agentic RAG Ecosystem, unifying core architecture, autonomous operations, product deployment, and constitutional governance.

---

## Foundation & Core Operating Phases (Phases 1–5)

### Phase 1: Core Foundation & Microservices
- **Goal**: Establish the base containerized stack, FastAPI orchestrator, and FastMCP subagents.
- **Shipped Components**: Docker stack (Qdrant, Ollama, n8n, SearXNG), FastAPI orchestrator (`orchestrator/main.py`), 3 FastMCP subagents (Local Data, Web Search, Cloud Storage), and Apprise notification router (`notifications/notifier.py`).
- **Status**: **Complete**.

### Phase 2: Hybrid Agentic RAG
- **Goal**: Implement high-precision hybrid retrieval with verifiable chunk provenance.
- **Shipped Components**: Dual dense vector + BM25 keyword search, Reciprocal Rank Fusion (RRF), Cross-Encoder / ONNX reranker (`rag/retriever.py`, `rag/reranker.py`), canonical chunk provenance schema (`rag/schema.py`), and LangGraph retrieval graph (`orchestrator/graph.py`).
- **Status**: **Complete**.

### Phase 3: Content Studio Workflows & Media
- **Goal**: Run complete multimodal content production chains (`brief -> research -> script -> storyboard -> render -> review -> publish`).
- **Shipped Components**: Content Studio roster and specialist subagents, media moments extractor, production state machine, render props and derived outputs (`orchestrator/production.py`, `media/render.py`, `media/registry.py`), and publish-blocking governance gates.
- **Status**: **Complete**.

### Phase 4: Autonomous Operating Layer
- **Goal**: Enable self-operating autonomy under strict budget and governance constraints.
- **Shipped Components**: Operating daemon (`orchestrator/daemon.py`) running a 60-second cycle, task state tracking, monthly budget circuit breaker ($50 cap via `orchestrator/cost_tracker.py`), unified memory recall and nightly consolidation (`memory/`), and Telegram/email channel pollers.
- **Status**: **Complete**.

### Phase 5: Product-Grade Deployment & Hardening
- **Goal**: Turn the ecosystem into a dependable, hardened production system.
- **Shipped Components**: Role-Based Access Control (viewer/operator/admin via `common/rbac.py`), loopback trust + Tailscale Serve proxying, Docker localhost port confinement, online SQLite snapshot backups (`deploy/backup.ps1`), non-destructive restore drills (`deploy/restore_drill.ps1`), Windows watchdog monitoring (`scripts/watchdog.ps1`, `C:\dev\wijerco-watchdog\`), and CI/CD secret scanning via Gitleaks.
- **Status**: **Complete**.

---

## November–December 2026 Expansion Phases

Building upon the initial 5 phases, the ecosystem underwent substantial evolution to reach full autonomous operational capability:

### Phase 0: Data Integrity & Real Sources (November 2026)
- **Scope**: Replaced fixture and mock data with measured sources.
- **Deliverables**: Real Higher Education Data (DoE/QILT) ingestion pipeline in `sector-intel/`; Command Centre explicit sample-data banner (`markSample()`) preventing silent seed fallback; incremental indexer with mtime/hash tracking and delta reporting.
- **Status**: **Complete**.

### Phase 2: Records Store & Google Workspace Integration (November 2026)
- **Scope**: Integrated personal productivity streams with strict privacy isolation.
- **Deliverables**: SQLite unified records store (`data/records.db`); automatic synchronization of Google Calendar events and Gmail (last 3 days) via `orchestrator/google_sync.py`; LLM-driven commitment and decision extraction; single-folder Google Drive sync (`WijerCo` folder); drafts-only safety (`authority.google-drafts-only`) ensuring no external messages are sent without approval.
- **Status**: **Complete**.

### Phase 3: 5-Job Command Centre PWA & Voice Cockpit (December 2026)
- **Scope**: Unified cockpit user experience and real-time offline performance.
- **Deliverables**: Responsive 5-job navigation (`Today`, `Ask`, `Approve`, `Work`, `System`); zero-CDN offline PWA bundle compiled via `esbuild` (`ui/dist/command_centre.bundle.js` + `ui/dist/command_centre.css`); service worker shell precaching (`ui/sw.js`); Radial voice cockpit (`ui/apex_voice.js`) with neural VAD, streaming VOSK partials, Whisper transcription, barge-in detection, and Kokoro ONNX local neural TTS.
- **Status**: **Complete**.

### Phase 4: Agent Quality & Workforce Expansion (December 2026)
- **Scope**: Scale organizational capability and ensure rigorous output quality.
- **Deliverables**: Full 62-specialist workforce across 12 departments (`workforce/`); job-based model policy (`orchestrator/model_policy.py`) selecting budget models for draft stages and strong models for client deliverables; pre-approval QA reviewer gates; automated weekly operational report generation (`orchestrator/weekly_report.py`).
- **Status**: **Complete**.

### Constitution Phases A–C: Governance & The Guard (December 2026)
- **Scope**: Formal constitutional constraints binding every autonomous action.
- **Deliverables**:
  - **Phase A**: Adopted Version 2 Constitution (`constitution/CONSTITUTION.md`, `rules.yaml`) with 7 Articles (Identity, Authority, Data, Spend, Memory, Conduct, Change).
  - **Phase B**: Built the Guard (`orchestrator/guard.py`) enforcing 3 authority tiers (`act`, `approve`, `human`), privacy scopes (`requires_local`), immutable path protection, and append-only SQLite ledger (`data/ledger.db`, `GET /ledger`).
  - **Phase C**: Closed all rule verification gaps: spoken voice action claims checking, Aaron-tier voice memory commands, personal data tagging, and automated test coverage in `tests/unit/test_constitution.py`.
- **Status**: **Complete**.

---

## Integration Status Summary

| Phase / Milestone | Period | Code Status | Verification |
|---|---|---|---|
| **Phase 1: Foundation** | July 2026 | **Complete** | Unit tests passing; Docker stack verified |
| **Phase 2: Hybrid RAG** | July 2026 | **Complete** | Recall benchmarks verified in `tests/eval/test_retrieval_recall.py` |
| **Phase 3: Content Studio** | July–August 2026 | **Complete** | Production state machine & deliverable tests passing |
| **Phase 4: Autonomous Layer** | August 2026 | **Complete** | Daemon loop, budget breaker & memory consolidation tested |
| **Phase 5: Product Deployment**| August–September 2026 | **Complete** | RBAC, watchdog, backup, and restore drill tested |
| **Phase 0: Data Integrity** | November 2026 | **Complete** | `markSample()` and real sector intel data published |
| **Phase 2: Records & Google** | November 2026 | **Complete** | Unit tests in `tests/unit/test_phase2_google.py` passing |
| **Phase 3: 5-Job PWA & Voice**| December 2026 | **Complete** | Offline esbuild bundle and voice WebSocket tested |
| **Phase 4: Workforce & Quality**| December 2026 | **Complete** | 62-agent workforce validated in `tests/unit/test_phase4_agent_quality.py` |
| **Constitution Phases A–C** | December 2026 | **Complete** | 100% of rules enforced and proven in `tests/unit/test_constitution.py` |

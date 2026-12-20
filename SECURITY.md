# Security & Governance Hardening

This document records the security architecture, access control policies, network boundary controls, and secret hygiene practices implemented across the Agentic RAG Ecosystem as of December 2026.

---

## 1. Network Boundary & Binding Architecture

The ecosystem operates on a defense-in-depth model across the two production nodes (`wijerco` mini-PC and `wijwork` workstation):

```
                        Off-Box Access (Phone / Laptop over Tailnet)
                                            │
                                            │ HTTPS (Port 443)
                                            ▼
                         ┌─────────────────────────────────────┐
                         │   Tailscale Serve (TLS Proxy)       │
                         │   wijerco.taila4c185.ts.net         │
                         └──────────────────┬──────────────────┘
                                            │ Forward to localhost:8000
                                            ▼
   Local Machine         ┌─────────────────────────────────────┐
   Loopback Traffic ───► │  FastAPI Orchestrator (127.0.0.1:8000)│
   (Trusted Admin)       └──────────────────┬──────────────────┘
                                            │
                                            ├─► FastMCP Agents (127.0.0.1:8001–8003)
                                            ├─► Notifier (127.0.0.1:8004)
                                            ├─► Indexer & Retriever (127.0.0.1:8005–8006)
                                            ├─► Voice Service (127.0.0.1:8009)
                                            │
                                            ├─► Qdrant (127.0.0.1:6333) [Docker]
                                            ├─► Ollama (127.0.0.1:11434) [Native / Docker]
                                            ├─► n8n (127.0.0.1:5678) [Docker]
                                            └─► SearXNG (127.0.0.1:8080) [Docker]
```

- **Loopback-Only Service Binding**: Every Python service and background agent binds strictly to `127.0.0.1` by default via the `HOST` environment variable (`common/security.py:bind_host`). Services are never directly exposed to the external network interface.
- **Docker Port Isolation**: In `docker-compose.yml`, all host port bindings are explicitly mapped to `127.0.0.1` (`127.0.0.1:6333:6333`, `127.0.0.1:11434:11434`, `127.0.0.1:5678:5678`, `127.0.0.1:8080:8080`). Containerized dependencies (Qdrant, n8n, SearXNG, Ollama) never expose unauthenticated TCP ports to physical LAN or tailnet interfaces.
- **Tailscale Serve Proxy**: Raw port 8000 is firewalled from non-loopback connections. Remote access from authorized devices on the tailnet connects through `tailscale serve --bg 8000`, which terminates TLS at `https://wijerco.taila4c185.ts.net` and proxies requests to `localhost:8000`. Raw external TCP connects to port 8000 are dropped silently by firewall rules.
- **CORS Lock-Down**: Broad `allow_origins=["*"]` policies are prohibited. Cross-Origin Resource Sharing is locked down via `common/security.py:cors_kwargs` to explicit browser origins (`http://localhost:8000`, `http://127.0.0.1:8000`, or configured `ALLOWED_ORIGINS`).

---

## 2. Authentication & Role-Based Access Control (RBAC)

API authorization is governed by `common/rbac.py` and `common/security.py`, defining three distinct role tiers:

| Role | Rank | Permissions | Credential Source |
|---|---|---|---|
| **viewer** | 0 | Read-only access to monitoring, feeds, and status endpoints. | `RBAC_ROLE_KEYS["viewer"]` |
| **operator** | 1 | Interactive Command Centre operations, chat, voice ask, task dispatch, Today records status, push subscription. | `API_KEY` or `RBAC_ROLE_KEYS["operator"]` |
| **admin** | 2 | Destructive/paid actions: cost resets, uploads, memory mutation, deliverables drafting, reindexing, Google sync, and operations routes. | `ADMIN_API_KEY` or `RBAC_ROLE_KEYS["admin"]` |

### Key Resolution & Verification
1. **Loopback Trust**: Requests originating from loopback addresses (`127.0.0.1`, `::1`, `localhost`) are automatically granted `admin` rank. This ensures local Command Centre operations, CLI scripts, and internal inter-service calls operate with zero authentication friction.
2. **Remote Enforcement**: Any caller arriving via non-loopback interfaces (e.g. over Tailscale Serve) must supply a valid `X-API-Key` HTTP header. For WebSocket connections (`/voice/ws`), where browsers cannot attach custom handshake headers, the key is accepted via the `?api_key=` query parameter.
3. **Distinct Operator vs Admin Keys**: `require_admin()` strictly validates that the supplied key matches an admin credential (`ADMIN_API_KEY` or `RBAC_ROLE_KEYS["admin"]`). Operator keys (`API_KEY`) receive HTTP 403 Forbidden on admin-only routes.
4. **Role Verification Endpoint**: `GET /ops/me` inspects the request context and returns the resolved role (`"viewer"`, `"operator"`, `"admin"`, or `"anonymous"`).

---

## 3. Path Confinement & SSRF Protections

- **Path Confinement (`common/security.py:confine_to_roots`)**:
  - All file reads and writes originating from user inputs or agent tools must pass strict root confinement checks.
  - Media pipelines (video, whisper, voice) restrict file operations to `MEDIA_INPUT_ROOT` and designated output directories.
  - Vault-reading endpoints (such as `agents/local_data_agent.py:read_note`) confine paths to `OBSIDIAN_VAULT_PATH`.
  - Directory traversal attempts (`../`) and absolute path escapes outside permitted boundaries are immediately rejected with HTTP 400 or HTTP 403.
- **Server-Side Request Forgery (SSRF) Defense**:
  - The web search agent (`agents/search_agent.py:fetch_url`) enforces protocol and IP destination validation prior to issuing HTTP requests.
  - Non-HTTP(S) schemes are blocked.
  - Target hostnames are resolved via `socket.getaddrinfo` and verified against `ipaddress.ip_address`. Private (`is_private`), loopback (`is_loopback`), link-local (`is_link_local`), and reserved (`is_reserved`) IP spaces are strictly rejected, preventing agents from probing internal microservices or cloud metadata endpoints.
- **Media Output Sanitization**: GPU workers (`gpu_workers/*.py`) bind to `127.0.0.1` by default, require API-key validation for non-loopback callers, and confine output filenames to the designated media output directory.

---

## 4. Constitutional Governance & The Guard

The ecosystem is bound by the **Apex Constitution** (`constitution/CONSTITUTION.md`, `constitution/rules.yaml`), enforced by `orchestrator/guard.py`:

- **3 Authority Tiers (`constitution/tools.yaml`)**:
  - `act`: Automated operations (read-only queries, summarisation, drafting, memory reading).
  - `approve`: Actions requiring explicit human confirmation (publishing, client deliverables, file sharing, Google drafts). When Aaron is present in chat or voice, an approval card is emitted; when unattended, unplaced or gated tools are held until approved.
  - `human`: Critical decisions permanently reserved for humans (academic governance, admissions exceptions, legal and financial liabilities). Calls in this tier are unconditionally refused.
- **Conduct Boundary (`conduct.never-claim-action`)**:
  - Agent outputs across chat, Telegram, and voice streams are reviewed by `guard.review_answer()`.
  - If an agent generates text stating that it has executed an external action (e.g. "I have updated the record", "I sent the email") without an actual tool execution occurring on that turn, a visible factual correction is automatically appended.
- **Immutability of Governance (`change.only-aaron-amends`)**:
  - The Guard hard-protects constitutional files from agent modification (`_PROTECTED = ("constitution/", "orchestrator/guard.py", "common/rbac.py", "common/security.py")`).
  - Self-improvement loops (`harness/store.py`) and agentic tool executors refuse any proposal or patch targeting protected files.
- **Unified Guard Ledger (`data/ledger.db`, `GET /ledger`)**:
  - An append-only SQLite database records every Guard decision, tool authorization, privacy scope evaluation, and memory tier write.
  - A ledger fault never halts operations, but all events are persistently logged for auditing.
- **Pre-Write Backups & Mutation Audits**:
  - Direct note-mutation endpoints (`/productivity/capture`, `/productivity/task/update`) write append-only records to `logs/audit.jsonl` and snapshot affected notes to `logs/vault_backups/` before applying modifications.

---

## 5. Secret Hygiene & Rotation History

### Automated Secret Scanning
- Secret scanning is enforced in git history via **Gitleaks** (`.gitleaks.toml`).
- Pre-commit hooks (`.pre-commit-config.yaml`) run `gitleaks protect --staged` before commits are accepted.
- Continuous Integration (`.github/workflows/ci.yml`) runs a full history scan (`gitleaks detect --source . --config .gitleaks.toml --fetch-depth=0`).

### Cloud Backup Isolation
- The nightly backup script (`deploy/backup.ps1`) archives application state, SQLite databases, and Qdrant snapshots into OneDrive.
- **Plaintext `.env` is excluded from cloud backup archives by default**, ensuring API keys and secrets do not sync into cloud storage in unencrypted form.

### Incident & Rotation History
- **August 2026 Key Rotation**: Exposed keys for Anthropic, OpenAI, Google AI Studio, and DeepSeek were revoked and rotated following an initial repository cleanup.
- **September 2026 n8n Deploy Webhook Rotation**:
  - *Root Cause*: A deploy credential file (`remote_deploy_credentials.json`) was correctly git-ignored, but an enclosing zip archive was committed to a repository.
  - *Remediation*: The webhook secret was rotated immediately (`deploy/wijerco-secure.ps1`), deploy bundles were untracked at all directory depths (`deploy/*.zip`), the offending bundle creation script was permanently removed, and credential quarantine procedures were established.
- **November–December 2026 Hardening**:
  - RBAC key separation completed across both `wijwork` and `wijerco` with unique 43-character keys.
  - Google Workspace credentials isolated to personal scope; drafts-only safeguards enacted.

---

## 6. Security Verification Checklist

Run the automated security and governance test suites to verify enforcement:

```powershell
Set-Location C:\dev\.swarm-worktrees\docs-refresh
$env:PYTHONPATH = 'C:\dev\.swarm-worktrees\docs-refresh'

# Run core security, RBAC, Guard, and Constitution tests
.\.venv\Scripts\python.exe -m pytest `
  tests/unit/test_security.py `
  tests/unit/test_rbac.py `
  tests/unit/test_guard.py `
  tests/unit/test_constitution.py `
  -q
```

To run a full local Gitleaks repository scan:
```powershell
gitleaks detect --source . --config .gitleaks.toml --verbose
```

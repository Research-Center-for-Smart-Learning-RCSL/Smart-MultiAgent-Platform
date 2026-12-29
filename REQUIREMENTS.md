# SMAP — Smart Multi-Agent Platform
## Software Requirements Specification (SRS)

**Document status:** Draft v1.0 — derived from `SMAP.md` design diagrams and the stakeholder Q&A session.
**Scope:** Full platform (no phased MVP). Self-hosted, containerized.
**Audience:** Architects, backend/frontend engineers, DevOps, QA.

---

## 0. How to read this document

- Chapters 1–5 describe the product and domain model.
- Chapters 6–15 describe each functional subsystem in detail.
- Chapters 16–20 describe cross-cutting concerns (security, observability, NFR).
- Chapters 21–25 describe the technical architecture, API surface, persistence schema, and deployment topology.
- Every requirement is tagged with an ID of the form `[Rxx.yy]` so that tests, tickets, and code reviews can reference it unambiguously.
- Where an answer was deferred to the design team during the Q&A, the decision is recorded here and marked with **"Recommendation applied"**.

### Companion documents

| File | Scope |
|---|---|
| `docs/workflow.schema.json` | Normative JSON Schema for `workflows.definition`. |
| `docs/workflow.schema.md` | Workflow execution model, SMAP Expression Language (SEL) v1, semantic linter rules, example. |
| `docs/operations.md` | Operational manual: logging, health checks, resource limits, Alembic policy, bootstrap CLI, RFC 7807 error catalog, runbooks. |
| `deploy/vault/policies/*.hcl` | Vault policies for backend (runtime) and rotation (operator). |
| `deploy/vault/README.md` | Vault bootstrap, key rotation, disaster scenarios. |

---

## 1. Product Overview

SMAP (Smart Multi-Agent Platform) is a self-hosted web application that lets users compose, orchestrate, and converse with groups of LLM-powered agents. Users bring their own API keys from third-party model providers (Anthropic Claude, OpenAI ChatGPT, Google Gemini). SMAP does not charge usage fees; all model costs are billed directly by the providers to the key owner.

### 1.1 Primary user value

1. Centralize personal and organizational AI keys with rotation, quota, and cost-control rules.
2. Compose agents with system prompts, RAG, Graph RAG, MCP tools, and cross-agent messaging.
3. Orchestrate multi-agent collaboration in chat rooms and workflows with visual editing.
4. Invite guests into workspaces via links without giving up account control.

### 1.2 Out-of-scope (explicitly)

- Paid subscriptions / platform billing.
- Content moderation of user-generated or guest-generated text/images.
- Public programmatic API for third parties.
- Automated backups and DR tooling (operator responsibility).
- Native mobile apps (responsive web is sufficient).
- Agent versioning and export/import. (Prompt templates are in scope as of §29; skill bundles are in scope as of §31 — a skill exports independently of any agent, and exporting one never exports an agent.)
- Cross-organization project migration or cloning.
- MFA in v1. (Google OAuth login is in scope as of §6.1a; other SSO/OIDC providers remain out of scope.)
- Voice/audio input.

---

## 2. Glossary

| Term | Definition |
|---|---|
| **Admin** | Platform operator. Has privileges equal to the owner of every Org/Individual resource, plus platform-level actions (ban, unban, delete users/IPs, read any data). |
| **Individual** | An end-user account (email + password). |
| **Organization (Org)** | A tenant container for shared projects and keys. Created by an Individual ("original creator"). |
| **Original Creator** | The Individual who created an Org. Immutable role. Cannot be demoted, cannot leave, only this user can delete the Org. |
| **Org Owner** | Role within an Org. Multiple Org Owners allowed. The Original Creator is always an Org Owner. |
| **Org Member** | Non-owner member of an Org. |
| **Project** | Collaboration unit. Owned by an Individual *or* by an Org. |
| **Project Owner / Project Member** | Project-scoped roles. |
| **Guest** | An anonymous or registered visitor who has been granted access to a specific Chat Room via a guest link. An anonymous guest holds a chatroom-scoped session without a user account; a registered user may also enter via a guest link using their existing account. Guests have no permissions outside that room. |
| **API Key** | A credential issued by a model provider and uploaded by a user. |
| **Individual Key** | Key owned by an Individual, usable in any project they participate in. |
| **Project Key** | Key attached to a specific project. Includes Individual Keys "carried" into a project (see §7). |
| **Key Group** | Ordered list of 1..N keys bound to an Agent; used for rotation and failover. |
| **Agent** | A configured LLM persona: system prompt, key group, RAG, MCP tools, A2A, Graph RAG. |
| **Workspace** | A project-scoped environment containing Chat Rooms and Workflow definitions. |
| **Chat Room** | A conversational channel inside a Workspace. |
| **Workflow** | A visual, enterprise-grade execution graph for multi-agent collaboration. |
| **A2A** | Agent-to-Agent protocol: an internal message-passing mechanism defined by SMAP (custom spec). |
| **MCP** | Model Context Protocol. Both built-in tool servers and user-provided servers are supported. |
| **Wake-up** | The event that causes a dormant agent to produce output. |
| **/compact** | Operation that summarizes context when it hits its cap, modeled after Claude Code's `/compact`. |

---

## 3. High-level Architecture

```
┌──────────────────────────────────────────────────────────────────────┐
│                        Browser (Vue 3 SPA, PWA)                      │
└──────────────────────────────┬───────────────────────────────────────┘
                               │ HTTPS  /  WebSocket
┌──────────────────────────────▼───────────────────────────────────────┐
│                    Nginx (TLS, gzip, static, WS)                     │
└──────────────────────────────┬───────────────────────────────────────┘
                               │
┌──────────────────────────────▼───────────────────────────────────────┐
│                   FastAPI API Gateway (stateless)                    │
│      - AuthN/AuthZ middleware    - Rate limiter    - i18n            │
└──┬────────────┬─────────────────┬───────────────┬────────────────────┘
   │            │                 │               │
   ▼            ▼                 ▼               ▼
┌──────┐  ┌───────────┐  ┌─────────────────┐  ┌─────────────────┐
│ WS   │  │ Workflow  │  │ Agent Runner(s) │  │ RAG / GraphRAG  │
│ Hub  │  │ Engine    │  │ (worker pool)   │  │ Builder workers │
└──┬───┘  └─────┬─────┘  └────────┬────────┘  └────────┬────────┘
   │            │                 │                    │
   │            └──── Event Bus (Redis Streams) ───────┘
   │                                      │
   ▼                                      ▼
┌───────────┐     ┌──────────┐     ┌─────────┐     ┌───────────┐
│PostgreSQL │     │  Redis   │     │ Qdrant  │     │  Neo4j    │
│(RDBMS +   │     │ (cache + │     │(vector) │     │ (graph)   │
│ FTS GIN)  │     │  streams)│     └─────────┘     └───────────┘
└───────────┘     └──────────┘

                  ┌──────────────────────────────┐
                  │  MCP Sandbox (Docker-in-     │
                  │  Docker, gVisor, egress GW)  │
                  └──────────────────────────────┘

                  ┌──────────────────────────────┐
                  │  Object Store (MinIO or FS)  │
                  │  for uploads, TTL 3 days     │
                  └──────────────────────────────┘

                  ┌──────────────────────────────┐
                  │  Secrets: HashiCorp Vault    │
                  │  (Transit engine for DEK)    │
                  └──────────────────────────────┘
```

**[R3.01]** The entire stack MUST be deployable via `docker compose up` from a single repository.
**[R3.02]** The system MUST sustain 100 concurrent heavy users (sending 1 message per 10 s on average, streaming responses, mixed RAG/Graph) on a 16-core / 32 GB host without visible UI lag (p95 server processing ≤ 500 ms excluding LLM roundtrip).
**[R3.03]** All services MUST expose `/healthz` and `/readyz` HTTP probes for orchestration.
**[R3.04]** The system follows **Domain-Driven Design** with bounded contexts: Identity, Tenancy, Keys, Agents, Knowledge (RAG/GraphRAG), Conversation, Workflow, Audit, Notification, Skills. Each context owns its own modules/tables; cross-context communication goes through application services and domain events.

---

## 4. Technology Stack (authoritative)

| Layer | Choice | Rationale |
|---|---|---|
| Frontend | Vue 3 + Vite + TypeScript + Pinia + Vue Router | Stakeholder choice. |
| UI toolkit | Element Plus or Naive UI | Mature, responsive, mobile-friendly. |
| Realtime transport | **WebSocket (native, via FastAPI)** for chat; SSE for one-way event streams (usage, audit tail) | Recommendation applied (Q47). WS is bidirectional and fits chat; SSE is simpler for push-only. Polling rejected as it cannot meet latency at 100 users. |
| Backend | Python 3.12 + FastAPI + Pydantic v2 + SQLAlchemy 2 (async) + Alembic | Stakeholder choice. |
| Worker runtime | **Arq** on Redis; Workflow engine uses custom FSM over the event bus. | Async long-running tasks, scheduled wake-ups, Graph RAG builders. Chosen over Celery because Arq is async-native (matches FastAPI), smaller surface, and reuses the same Redis instance as the event bus. |
| Event bus | Redis Streams (in-process consumers via Arq / python-redis) | Stakeholder choice. |
| RDBMS | PostgreSQL 16 | Stakeholder choice. Full-text search uses `tsvector` + GIN. |
| Cache / sessions / rate-limit | Redis 7 | Stakeholder choice. |
| Vector store | **Qdrant** | Recommendation applied (Q9). Docker-native, gRPC+REST, payload filtering, scales beyond 100 users. `pgvector` considered but loses performance on rerank workloads. |
| Graph store | Neo4j 5 Community | Stakeholder choice. |
| Object store | MinIO (S3-compatible) | Self-hosted, containerized. Supports lifecycle rules for 3-day expiry. |
| Secrets | HashiCorp Vault (Transit + KV) | Envelope encryption for API keys. See §7.6. |
| Sandbox | Docker + gVisor runtime, ephemeral containers, egress proxy | See §11.3. |
| Reverse proxy | Nginx | TLS, WS upgrade, static caching. |
| i18n | `vue-i18n` on frontend, `babel`/`gettext` on backend | English locale only in v1; structure for N locales. |
| Observability | OpenTelemetry SDK → OTLP collector → Grafana Tempo/Loki/Prometheus (optional; structural only) | Audit logs are a product feature (see §17), separate from ops observability. |

---

## 5. Roles, Scopes, and Permission Matrix

### 5.1 Role scoping

Roles are scoped to resources, not global. One user may simultaneously be `OrgOwner(A)`, `OrgMember(B)`, `ProjectOwner(P)`, `ProjectMember(Q)`, `Guest(ChatRoom R)`.

- Fixed role set (Q19): `Admin`, `OrgOwner`, `OrgMember`, `ProjectOwner`, `ProjectMember`, `Guest`. No custom roles.
- **[R5.01]** `Admin` is platform-level and NOT assignable through the UI; set via a bootstrap CLI or a `seed_admins` env list on first boot.
- **[R5.02]** The **Original Creator** flag on an Org is a separate, immutable bit, orthogonal to `OrgOwner`. The Original Creator is always an Org Owner and cannot demote, leave, or be removed.
- **[R5.03]** Individuals can create projects without an Org; such projects are owned by the Individual (`owner_type = 'user'`). Org Owners are automatically Project Owners on every project in their Org (`OrgOwner → ProjectOwner` inheritance is computed, not stored, to avoid drift).
- **[R5.04]** `Guest` is a per-Chat-Room access grant obtained via a guest link. A guest may be (a) an anonymous visitor who holds a chatroom-scoped session backed by a `guest_sessions` row and a guest JWT (`token_use: "guest_access"`) without a user account, or (b) a registered Individual who enrolls via the legacy `chatroom_guests` path. Guest status is per-Chat-Room; a registered user who is a Guest in Room A may be a full member elsewhere. Anonymous guest sessions are scoped to a single chatroom; the JWT carries a `chatroom_id` claim enforced by the auth middleware and the room access check.
- **[R5.06]** Member Group membership (§13.2a) is orthogonal to the role set. Like `Guest`, it is a per-resource grant evaluated by the chat-room access check, never a seventh role, and it confers no capability in the §5.2 matrix. The fixed role set of §5.1 is unchanged.

### 5.2 Permission matrix

Legend: ✓ allowed, ✗ denied, ∘ allowed only on resources the user owns, `—` not applicable.

| # | Capability | Admin | Org Owner | Org Member | Project Owner | Project Member | Guest |
|---|---|---|---|---|---|---|---|
| 1 | View API key **plaintext** (ever) | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |
| 2 | Upload API key (Individual scope) | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ |
| 3 | Delete own uploaded key | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ |
| 4 | Delete *others'* key within Project | ✓ | ✓ | ✗ | ✓ | ✗ | ✗ |
| 5 | View Key usage (project scope) | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ |
| 6 | Adjust Key settings (rotation/limits) | ✓ | ✓ | ✗ | ✓ | ✗ | ✗ |
| 7 | Create Org | ✓ | — | — | — | — | ✗ |
| 8 | Delete Org | ✓ | only Original Creator | ✗ | — | — | ✗ |
| 9 | Add/remove Org Owner | ✓ | ✓ (cannot touch Original Creator) | ✗ | — | — | ✗ |
| 10 | Invite/remove Org Member | ✓ | ✓ | ✗ | — | — | ✗ |
| 11 | Create Project under Org | ✓ | ✓ | ✓ | — | — | ✗ |
| 12 | Create Project under Individual (self-owned) | ✓ | ✓ (owned by self, not by Org) | ✓ (owned by self) | — | — | ✗ |
| 13 | Delete Project | ✓ | ✓ | ∘ (only if created and currently Project Owner) | ✓ | ✗ | ✗ |
| 14 | Invite/remove Project Member | ✓ | ✓ (inherited) | ✗ | ✓ | ✗ | ✗ |
| 15 | Create/edit Agent, Key Group, RAG set, Skill (project/agent scope) | ✓ | ✓ | ✗ | ✓ | ✗ | ✗ |
| 16 | Create Workspace, Chat Room, Workflow | ✓ | ✓ | ✗ | ✓ | ✗ | ✗ |
| 17 | Send messages in Chat Room | ✓ (any) | per room ACL | per room ACL | per room ACL | per room ACL | per room ACL |
| 18 | Create / revoke Guest invite link | ✓ | ✓ | ✗ | ✓ | ✗ | ✗ |
| 19 | Export chat history | ✓ | ✓ | ∘ (own messages) | ✓ | ∘ (own messages) | ✗ |
| 20 | Manually delete chat message | ✓ | ✓ | ∘ (own) | ✓ | ∘ (own) | ∘ (own) |
| 21 | View audit log | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ |
| 22 | Ban user / IP | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ |
| 23 | Delete any user | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ |
| 24 | Read *any* user's data | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ |
| 25 | Configure org prompt assistant / org templates (§29) | ✓ | ✓ | ✗ | ✗ | ✗ | ✗ |
| 26 | Configure personal prompt assistant / personal templates (§29) | ✓ (own) | ✓ (own) | ✓ (own) | ✓ (own) | ✓ (own) | ✗ |
| 27 | Configure org skills (§31) | ✓ | ✓ | ✗ | ✗ | ✗ | ✗ |
| 28 | Read agent configuration: prompt, model settings, tools, skills (agent and project scope), workspace files, A2A dead letters | ✓ | ✓ | ✗ | ✓ | ✗ | ✗ |
| 29 | Change a room's agent wake-up settings ([R15.25]) and bubble colour ([R13.78]) | ✓ | ✓ | ∘ (room creator) | ✓ | ∘ (room creator) | ✗ |

**Row 19 — what a narrowed export contains.** A `∘` export contains the caller's own messages plus all agent and system messages in the room; messages sent by *other users*, together with their edit histories and attachments, are excluded. The narrowing is applied in the query predicate, so excluded rows are never read. Guests cannot export at all: the Guest cell is `✗`, matching `docs/UI/07-conversation.md` ("Guest sessions have limited permissions: … no export").

**Row 29 — room wake-up settings and bubble colour.** The caller must also be able to read the room. `∘` admits the room's current creator. An observer binding's settings are managed only by the room creator and Admin ([R28.02]), whatever the row says for other roles. The row grants no read of the agent's configuration; that stays row 28.

**[R5.05]** All authorization MUST be enforced server-side in a single `permissions` service. Frontend visibility is advisory only.

**[R5.07]** Project-scoped reads require a project role: Project Owner, Project Member, or the Project Owner role an Org Owner inherits ([R5.03]). An Org Member role alone, held through the project's parent organization ([R8.09]), admits only the reads that lead to a chat room admitting Org Members: the project, its workspace list, a workspace, a workspace's room list, and agent names. The two lists stay filtered to what the caller can open ([R13.32]). Agent names are readable by every project role and on that path; the rest of an agent's configuration follows row 28.

---

## 6. Identity & Access Management

### 6.1 Registration and login

- **[R6.01]** Sign-up: email + password + CAPTCHA challenge (hCaptcha or Cloudflare Turnstile — Admin-configurable). Password policy: ≥ 10 chars, ≥ 1 letter, ≥ 1 digit, ≥ 1 symbol. Hashing: **Argon2id** (memory 64 MiB, time 3, parallelism 2). Argon2id is chosen over Bcrypt to avoid Bcrypt's 72-byte silent truncation and to get memory-hardness against GPU cracking.
- **[R6.02]** Email verification: user receives a verification token link; account is in `pending` state until verified. Unverified accounts cannot create Orgs/Projects nor accept project/org invites. **Exception:** anonymous guest-link access ([R5.04a]) requires no account and no email verification; the guest token in the URL is the sole credential. Verification tokens are delivered via `GET /api/auth/verify-email?token=<b64url>` (query form, magic-link pattern) and consumed server-side.
- **[R6.03]** Login returns:
  - a short-lived **JWT access token** (15 min, signed **RS256**; signing private key stored as a Vault Transit key — never on the application filesystem; public key(s) distributed to backends for verification).
  - a long-lived **refresh token** (30 days, rotating; the hash of the token is the key in Redis `session:{sha256(refresh_token)}` with the session record as value).
  - Access-token revocation: an in-memory + Redis `jti_denylist:{jti}` set with TTL equal to token TTL; the auth middleware checks each request's `jti` against the denylist. Adding a jti happens on logout, password change, ban, or detected compromise.
  - Key rotation: JWT keys carry a `kid` header; rotated quarterly, with a 7-day overlap where both old and new `kid` verify.
- **[R6.04]** Failed-login throttling: 5 attempts / 15 min / account + 20 attempts / 15 min / IP → 15 min lockout, audit logged.
- **[R6.05]** Password reset via emailed one-time token (valid 30 min, single-use).
- **[R6.06]** Users can change their email (requires re-verification) and password (requires current password). A password change invalidates all existing refresh tokens of that user and denylists all currently-valid access tokens.
- **[R6.07]** Account self-deletion soft-deletes the account; the Admin can still recover within 60 days. **Exception**: if the user is the Original Creator of any Org with other active members, self-deletion is blocked until the Original-Creator role is transferred (see §8.5).
- **[R6.08]** Session termination: user can revoke individual refresh tokens ("sessions") from their profile page. Revoking a session also denylists the jti of any access token issued from that session's last refresh.

### 6.1a Google sign-in (OAuth/OIDC)

- **[R6.14]** Users may authenticate with Google via the OpenID Connect Authorization
  Code flow with PKCE, as an alternative to email+password. The client secret is stored in
  Vault KV (`secret/smap/config/google_oauth`), never on the application filesystem or in
  env. `authorize` and `callback` are unauthenticated, rate-limited endpoints (see R19.01).
  The `id_token` is verified against Google's JWKS with the algorithm pinned to RS256, plus
  `iss`, `aud` (our client id), `exp`, and `nonce`; `state` is single-use and bound to the
  initiating browser via a short-lived cookie (login-CSRF defense).
- **[R6.15]** A successful Google authentication issues the same session artifacts as
  R6.03 (RS256 access token, rotating refresh token, Redis session, jti revocation) and is
  subject to the same ban/lockout/deleted gates (R6.04, R6.13). A first-time Google user
  with no existing account is provisioned directly as `active` + `email_verified=true`,
  bypassing R6.02 email verification; any Google account is accepted (no Workspace-domain
  restriction).
- **[R6.16]** Email-collision binding: a Google login whose verified email matches an
  existing account is bound to that account. If the existing account is already
  email-verified, the Google identity is auto-linked. If it is not yet verified, the
  identity is linked, the account is marked verified, and the existing password is
  invalidated (a reset is required to reuse password login), closing the pre-registration
  takeover vector. A Google `id_token` reporting `email_verified=false` is rejected.
- **[R6.17]** A logged-in user may link and unlink a Google identity from their profile.
  One Google account (`sub`) maps to at most one user; a user has at most one Google
  identity. Unlinking is refused when it would remove the account's only remaining
  credential (no password and no other linked identity) until a password is set; a
  passwordless account may set an initial password via an emailed set-password token. Link
  and unlink are audit-logged (`auth.oauth.account_linked` / `auth.oauth.account_unlinked`).

### 6.2 Invitations

- **[R6.09]** Org invitations: Org Owner sends invite by email. If invitee has no account, the invite link lands on a sign-up page; after sign-up + email verification, they are automatically enrolled in the Org. The invite-creation response additionally returns the accept link to the inviter so an installation without outbound mail can deliver it out of band; the response is identical whether or not the address already has an account, and the link is returned only at creation, never by a read endpoint. An invitee who already has an account also receives the invite in their in-app invite inbox, with no mail involved.
- **[R6.10]** Project invitations: same UX, Project-scoped.
- **[R6.11]** Chat Room Guest links (§13): a URL token that anyone can open. The visitor enters a display name and joins the room immediately as an anonymous guest. No registration or login is required. A visitor who is already logged in is offered a choice between anonymous guest entry and entering with their registered account.
- **[R6.12]** Guest links **cannot be expired, password-protected, or use-capped** (explicit stakeholder decision, Q43). A room's guest link can be rotated by those who manage it (matrix row 18): the old link stops admitting new guests, while guests already in the room keep their sessions. Guest access is otherwise revoked by turning guest links off, deleting the Chat Room, removing or banning the specific guest ([R13.07a]), or banning the specific user ([R6.13]).
- **[R6.13]** Bans (Admin only): can ban by user-id, by email, or by IP. Banned users/IPs receive HTTP 403 on any endpoint. All bans are audit-logged.
- **[R6.18]** An Admin may provision an account (email, optional display name) without the account holder present. The account is created `pending` and unverified with no password, and the Admin receives two single-use links to hand over: a set-password link (R6.05 semantics) and an email-verification link (R6.02 semantics). Both may be re-issued on demand. Provisioning does not bypass the email-domain policy of R19a.13, does not create any Org or Project membership, and does not mark the address verified: R6.02's gates apply to the provisioned account exactly as they apply to a self-registered one.

---

## 7. API Key Management

### 7.1 Providers

- **[R7.01]** Supported providers and their declared capabilities:

  | Provider | `llm_chat` | `embedding` | `rerank` |
  |---|:---:|:---:|:---:|
  | `claude` (Anthropic) | ✓ | ✗ | ✗ |
  | `openai` | ✓ | ✓ | ✗ |
  | `gemini` (Google) | ✓ | ✓ | ✗ |
  | `voyage` | ✗ | ✓ | ✗ |
  | `cohere` | ✗ | ✗ | ✓ |
  | `openai_compat` | configurable | configurable | ✗ |

  `openai_compat` is a generic provider for any endpoint serving the OpenAI Chat Completions wire protocol. Its capabilities (`llm_chat`, `embedding`) are declared per key in a `config` object at upload time; the defaults are `llm_chat` and `embedding`. The `config` object carries `base_url` (required), `label` (optional display name), `timeout_s` (optional HTTP timeout in seconds, default 120, max 3600), and `capabilities` (optional subset of `["llm_chat", "embedding"]`). An optional `proxy_headers` dict supplies extra HTTP headers merged into every outbound request (e.g. proxy authentication); these are stored encrypted and validated against a blocklist of protocol-sensitive header names.

  A Key may be used only where its provider declares the capability. A Key Group (§7.4) accepts only `llm_chat`-capable keys. RAG embedding configs (§10.1) accept only `embedding`-capable keys. RAG rerank configs (§10.2) accept only `rerank`-capable keys. Validation is done at Agent/RAG save time by the backend; mismatches are rejected with 422.

- **[R7.02]** Each provider has a validation endpoint hard-coded in the platform:
  - Anthropic: `POST /v1/messages` with a 1-token stub.
  - OpenAI: `GET /v1/models`.
  - Gemini: `GET /v1/models`.
  - Voyage: `POST /v1/embeddings` with `input:["ping"]`.
  - Cohere: `GET /v1/models`.
  - OpenAI-compatible (`openai_compat`): `GET {config.base_url}/models`. The base URL is user-supplied and validated at upload time: must be HTTPS (HTTP allowed only with `SMAP_ALLOW_HTTP_PROVIDERS=true`), must not resolve to a private, link-local, or loopback IP address. DNS resolution is re-checked at call time to prevent rebinding.
  These are invoked at upload time (R7.03 §7.2).

### 7.2 Upload flow

1. User submits `{provider, name, secret}` over HTTPS to `POST /api/keys`.
2. Backend immediately performs the provider validation call.
3. On success: `test_status = 'ok'`, key stored encrypted (see §7.6).
4. On failure: the record is stored with `test_status = 'failed'` and the failure message surfaced in the UI. The user may retry validation (`POST /api/keys/{id}/retest`) or delete the key.
5. **[R7.03]** **Plaintext of the key is never returned to any caller, including the uploader, including the Admin, after the initial creation request ends.** The API response after upload contains a masked preview (e.g., `sk-ant-...xE9a`) and the test status only. There is no "reveal" endpoint.

### 7.3 Key scopes

- **Individual Key**: owned by a user, listed under their personal key registry.
- **Project Key**: Individual Key **carried** into a specific project. Mechanically this is a `key_projects` junction row with `carried = true` plus a per-project override of rotation/limit settings. The *secret* is not copied.
- **[R7.04]** When a user leaves a Project or is removed, all `key_projects` rows where `key.owner_user_id = removed_user_id` are revoked. Active outbound calls using those keys complete but no new calls are issued.
- **[R7.05]** Carried keys can be used by Project Owners to build Key Groups. Project Owners can view **usage**, can view **rotation/limit settings**, but cannot view the secret (R7.03) and cannot transfer the key to another project.

### 7.4 Key Groups (rotation + limitation)

- **[R7.06]** A Key Group is an **ordered** list of keys (explicit priority: 1, 2, 3, …). Stakeholder chose ordered priority over round-robin (Q27).
- **[R7.07]** Rotation triggers are defined by the group creator (Q25). Configurable per group:
  - `rotate_on_error_codes`: list of HTTP/provider codes (e.g. 429, 500, 502, 503). When any listed code is returned, advance to next key immediately.
  - `rotate_on_token_quota`: boolean. If true, once the current key hits its hourly token cap (§7.5), the scheduler skips it until refresh.
  - `retry_on_error`: boolean. If true, apply exponential backoff before rotating. Parameters: `initial_delay_ms` (default 500), `multiplier` (default 2.0), `max_delay_ms` (default 30 000), `max_retries` (default 3), `jitter_pct` (default 20).
- **[R7.08]** When **all** keys in the Group are unavailable:
  - If the unavailability is due to **token quota only** (no errors), the scheduler queues the request up to `queue_wait_seconds` (default 60) and retries at the earliest refresh time. If still unavailable, returns `503 Key Group exhausted` to the caller.
  - If the unavailability is due to **API errors** from all keys, the scheduler continues exponential backoff until `max_retries` is exhausted on every key, then returns `503`.
- **[R7.09]** Usage Limitation scope: set per Key, inside the Key Group. Unit: **per hour** (Q28). Fields:
  - `max_input_tokens_per_hour`, `max_output_tokens_per_hour`, `max_requests_per_hour`. Any field omitted = unlimited.
- **[R7.09a]** A Key Group reference held by any resource (an Agent's `key_group_id`, a Knowledge
  Map or GraphRAG config's `builder_key_group_id`) must resolve to a **live** Key Group in the
  **same project** as the referring resource, and this is re-verified at **dispatch time**, not
  only when the reference is written. A deleted Key Group issues no new provider calls (the
  `[R7.04]` principle applied to the group rather than the carry); in-flight calls complete. A
  turn or build that cannot satisfy this is skipped or failed with an actionable reason and an
  audit record — never silently, and never by falling through to "no keys available", which is
  indistinguishable from exhaustion.
- **[R7.10]** The scheduler maintains a per-key sliding-window counter in Redis (1-minute buckets for the trailing 60 minutes) to enforce hourly limits accurately.
- **[R7.11]** **UI notification**: when any key in a Group exceeds 80 % of *any* of its hourly limits, raise an in-app notification (Q29) to all Project Members with usage-view permission. No email or webhook.

### 7.5 Usage accounting

- **[R7.12]** Every outbound provider call is recorded: `(key_id, agent_id, chatroom_id, input_tokens, output_tokens, request_ms, http_status, error_code_if_any, timestamp)`. This feeds the per-hour limiter and the UI usage dashboard.
- **[R7.13]** Usage is retained for **13 months** to allow year-over-year comparisons. After 13 months, rows older than the cutoff are aggregated into daily totals and the raw rows deleted.
- **[R7.14]** SMAP does **not** reconcile with provider-side bills. The counters reflect only SMAP-side observations (stakeholder decision: no billing responsibility).

### 7.6 Key encryption at rest (Recommendation applied, Q22)

**Chosen scheme: Vault Transit + envelope encryption with per-record DEK.**

1. A Vault Transit key `smap/keys/provider-secret` exists (AES-256-GCM, exportable = false, deletion_allowed = false).
2. Per-record flow:
   - Generate a 256-bit DEK via `vault write -f transit/datakey/plaintext/smap/keys/provider-secret`.
   - Encrypt the provider secret locally with `DEK` (AES-256-GCM, fresh 96-bit nonce per write).
   - Store in Postgres: `ciphertext (bytea)`, `nonce (bytea)`, `dek_wrapped (bytea)` (the Transit-wrapped DEK), `ciphertext_hmac (bytea)` for tamper detection.
   - The plaintext DEK is zeroized from process memory immediately after use.
3. At outbound-call time, the Agent Runner:
   - Fetches `(ciphertext, nonce, dek_wrapped)` from DB.
   - Calls `vault write transit/decrypt/...` with `dek_wrapped` → plaintext DEK.
   - Decrypts ciphertext in memory, uses the secret for one outbound HTTPS call, zeroizes.
4. Vault root token and unseal keys live outside the Postgres database and outside the application container. Vault must be unsealed at boot by an operator (Shamir 3-of-5 in production, auto-unseal optional).
5. Postgres backups are encrypted at rest (operator-managed) but even a full Postgres dump does not leak plaintext keys without access to Vault.

**[R7.15]** No API, UI, or admin tool shall decrypt a key to display it. Decryption is invoked only by the Agent Runner for outbound calls, and the plaintext does not cross process boundaries.

**[R7.16]** The `api_keys` table carries a `config` JSONB column (default `'{}'`). For `openai_compat` keys, this column stores the validated provider configuration (`base_url`, `label`, `timeout_s`, `capabilities`). For all other providers, it is empty (`{}`). The config is validated at upload time against a strict schema; invalid config is rejected with 422. The config is not encrypted (it contains no secrets). `openai_compat` keys may additionally carry `proxy_headers` (extra HTTP headers merged into every outbound request): these are stored encrypted via the same Vault Transit envelope as the key secret, not in the plaintext `config` column. Header names are validated against a blocklist (Authorization, Content-Type, Content-Length, Host, Transfer-Encoding, Connection, Upgrade, Proxy-Authorization) and constrained to 20 entries with name max 128 and value max 4096 characters; CRLF in names or values is rejected.

---

## 8. Organizations, Individuals, Projects

### 8.1 Organization lifecycle

- **[R8.01]** Any verified Individual can create an Org. The creator is tagged `is_original_creator = true, role = OrgOwner`. Both bits are persisted.
- **[R8.02]** An Org may have multiple Org Owners.
- **[R8.03]** The Original Creator cannot:
  - Leave the Org (`DELETE /api/orgs/{id}/members/self` returns 403).
  - Demote themselves from OrgOwner to OrgMember.
  - Be demoted or kicked by any other Org Owner or Admin (Admin *can* delete the Org entirely, which also deletes the creator's membership).
- **[R8.04]** Only the Original Creator can delete an Org. Admin can also force-delete (platform governance).
- **[R8.05]** Org creation automatically creates a default Project named `Default Project` (Q30).

### 8.2 Individual-owned projects

- **[R8.06]** Any verified Individual can create a Project they personally own (`owner_type = 'user'`), independent of any Org. They become Project Owner. They can invite other Individuals as Project Members.
- **[R8.07]** Individual-owned projects cannot be moved into an Org (Q31: no migration).

### 8.3 Project membership

- **[R8.08]** Within an Org, all Org Owners are implicitly Project Owners of every project in that Org (computed at authorization time, not persisted, per R5.03).
- **[R8.09]** Org Members are not implicitly Project Members; they must be invited to each Project individually.
- **[R8.10]** Project Owners can invite/remove Project Members (both Org Owners and Org Members of the same Org, when Org-owned; any Individual when Individual-owned).

### 8.4 Deletion semantics (soft delete, Q32)

- **[R8.11]** Deleting an Org or a Project soft-deletes it (`deleted_at = now()`). It becomes invisible to non-Admin users immediately.
- **[R8.12]** A nightly job permanently deletes rows whose `deleted_at` is older than 60 days. Cascaded cleanups:
  - All Key Groups in the project (Keys themselves remain on owner's Individual registry).
  - All Agents, Workspaces, Chat Rooms, Messages, Attachments, Workflows, Graph RAG data.
  - All RAG documents and vector entries.
  - All project- and org-scoped Skills (§31), their bundled files and MinIO objects, and their agent bindings.
  - **Research-retention exception (activities):** a soft-deleted Chat Room is not purged while any of its `activity_submissions` carries a `retain_until` timestamp still in the future (per-activity-type `retention_days`, [R30.20]). The room and its structured submissions purge together once every retention horizon has lapsed.
- **[R8.13]** Within the 60-day window, Admin may restore a soft-deleted resource via `POST /api/admin/restore/{type}/{id}`, where `{type}` is one of `user`, `org`, `project`, `agent`, `workflow`, `chatroom`. Restore clears `deleted_at`; it does not cascade to child resources and does not re-check the 60-day age. Each restore emits an `admin.restore_resource` audit event.
- **[R8.14]** Individual account deletion triggers soft-delete of all **Individual-owned** Projects, and removes the user from all other memberships. For Orgs the user is the Original Creator of, see §8.5 — account deletion is blocked until the role is transferred or the Org is deleted. Same 60-day recovery window applies to soft-deleted resources.

### 8.5 Original Creator role transfer

The Original Creator is the only user who can delete the Org (R8.04), so losing this user without succession would orphan the Org. To prevent this, the role is **transferable but only with explicit consent**.

- **[R8.15]** The Original Creator can initiate a transfer to any other **current Org Owner** (not an Org Member; they must be promoted to Owner first). Targets who are not already Org Owners are rejected.
- **[R8.16]** Transfer protocol:
  1. Original Creator calls `POST /api/orgs/{id}/original-creator-transfers` with `{target_user_id}`. Returns `transfer_id`.
  2. The target Org Owner receives an in-app notification with accept/reject actions.
  3. Target accepts: `POST /api/orgs/{id}/original-creator-transfers/{transfer_id}/accept`. The `org_members.is_original_creator` bit flips atomically from initiator → target. Audit-logged.
  4. Target rejects or ignores: request expires after **7 days** and is discarded.
  5. Initiator can cancel: `DELETE /api/orgs/{id}/original-creator-transfers/{transfer_id}` before acceptance.
- **[R8.17]** At most one pending transfer per Org at any time. New requests while one is pending are rejected with 409.
- **[R8.18]** When a user with Original Creator status attempts account self-deletion:
  - If the user is Original Creator of **zero Orgs with other active members**, self-deletion proceeds (R8.14).
  - If the user is Original Creator of **one or more Orgs with other active members**, self-deletion is blocked (HTTP 409) with a list of affected Org IDs. The user must either:
    (a) transfer Original Creator to another Org Owner in each such Org, or
    (b) delete each such Org first (which, as Original Creator, they can do).
- **[R8.19]** An Admin can force-transfer Original Creator bypassing consent, in cases where the Original Creator account is inaccessible (bounced email, permanent absence). Always audit-logged as `org.original_creator_force_transferred`.

---

## 9. AI Agents

### 9.1 Composition

An Agent is defined by:

| Field | Type | Notes |
|---|---|---|
| `name` | string | Unique per project. |
| `model_hint` | enum | `claude` / `openai` / `gemini` — picks routing among the selected Key Group. |
| `model_id` | string nullable | The provider model this agent runs on. `NULL` means the platform default for `model_hint`. Not restricted to the catalog: a Project Owner may name any model id the provider accepts. |
| `effort` | enum nullable | Cross-provider reasoning-effort level, mapped per provider at the adapter boundary. `NULL` means the provider's own default. A value the selected model does not accept is not sent. |
| `key_group_id` | FK | Exactly one (Q34). |
| `system_prompt` | text | The agent's identity and standing instructions; sent verbatim every turn. Procedures belong in Skills (§31). |
| `rag_config_id` | FK nullable | See §10. |
| `knowmap_config_id` | FK nullable | Per-agent Knowledge Map binding ([R11.14]). See §11. |
| `mcp_servers` | list | See §12. |
| `a2a_enabled` | bool | Whether this agent can call/receive A2A. |
| `context_mode` | enum | `general` or `compact` (Q39). |
| `context_token_cap` | int | Trigger for `/compact` when `context_mode = compact`. |
| `skill_index_token_cap` | int | Cap on the Skills index block (§31); default 3 000, hard max 16 000. Null means the default. |
| `wakeup_config` | JSON | See §15. |
| `workflow_capabilities` | JSON | `{can_instruct, can_approve, can_create_subagent, max_subagents_alive}` — booleans + max-subagents cap per §15.6. |

- **[R9.01]** A Project Owner may create unlimited agents. Hard platform cap: 1 000 agents per project (prevents runaway DoS).
- **[R9.02]** Agents are not versioned; no export/import (Q41). Editing overwrites in place. Prompt templates (§29) may be inserted at authoring time; an applied template leaves no persistent link to its source. Skills (§31) differ: an agent's bound skills **are** a persistent link (`agent_skills`), and a skill exports on its own — but a skill export contains no agent, and agent export remains out of scope. A shipped example agent pack ([R30.35]) is instantiated the same way a template is: it creates ordinary project-scoped agents and leaves no persistent link to the pack, and it is not an import mechanism — no agent from any project can be serialized into one.
- **[R9.03]** Deleting an Agent soft-deletes it for 60 days (consistent with R8.11) since agents may be referenced by historical chat messages.
- **[R9.03a]** **Model capability table.** The platform holds one capability record per catalogued provider model: its context window and, per request parameter (reasoning effort and its accepted values, sampling controls, vision input), whether that model accepts it. The record is the single source for the agent-config UI, which does not offer a control the selected model refuses, and for request shaping at the adapter boundary, which does not send one. A model id outside the table resolves to a conservative floor: no optional parameter is sent, and the provider's lowest catalogued context window applies. Each record carries the source and date of its verification.

### 9.2 Prompt Read Strategy — superseded by §31

Q36 asked for both "inline every call" and "retrieve on demand" to be offered. Both remain offered: inline-every-call is `system_prompt` ([R9.01]-[R9.03]); retrieve-on-demand is the Skill aggregate (§31), which carries an index in the system prompt and fetches bodies via `read_skill`. The former `prompt_strategy` enum and its `load_prompt_section` tool ([R9.04]-[R9.08], removed 2026-07-16) implemented on-demand retrieval inside `agents.system_prompt` itself; that carrier is withdrawn in favour of §31, which adds the reuse, packaging, and portability it lacked. The Anthropic skills / Claude Code skill-loader analogy recorded here for Q66 is carried forward to §31.

### 9.3 Context Management (Q39)

- **[R9.09]** `context_mode = general`: unbounded growth. The system sends the entire chat history (subject to the selected model's hard context limit, at which point the provider will error; this is surfaced to the UI).
- **[R9.10]** `context_mode = compact`: when the running token count of the *next* request would exceed `context_token_cap` (default: 75 % of the selected model's context limit), the system runs `/compact`:
  1. Select the oldest un-compacted range of messages.
  2. Use the same Agent's Key Group to issue a summarization call with a system prompt modeled after Claude Code's `/compact` ("Summarize the following conversation preserving decisions, file paths, and open questions. Output ≤ 2 000 tokens").
  3. Replace the range with a single system-role message tagged `"type":"compact_summary"`.
  4. The user-visible chat log is unchanged; only what is sent to the model changes.
- **[R9.10a]** An Agent's `context_token_cap` override is bounded above by the widest model
  context window the platform supports (currently 1 000 000; see the model catalog). A
  value above it is rejected at the API with a 422 and by a DB constraint: it cannot be honoured by
  any provider, and in compact mode it would suppress compaction entirely and guarantee a rejected
  request. `NULL` continues to mean the provider-derived default.
- **[R9.11]** `/compact` is retryable; on failure the system keeps the original context and logs the failure to audit.

### 9.4 A2A (Agent-to-Agent)

Custom SMAP protocol (Q35).

- **[R9.12]** Transport: internal only, no external exposure. Messages flow via the event bus.
- **[R9.13]** Message schema (JSON):
  ```json
  {
    "id": "uuid",
    "from_agent": "uuid",
    "to_agent": "uuid | 'broadcast:workspace'",
    "workflow_run_id": "uuid | null",
    "type": "call | reply | notify | instruct",
    "payload": { "text": "...", "tool_calls": [...] },
    "correlation_id": "uuid",
    "created_at": "RFC3339"
  }
  ```
- **[R9.14]** Each agent has an inbox (Redis Stream named `a2a:agent:{agent_id}`). Agents consume in FIFO order.
- **[R9.15]** Synchronous A2A: the `call` type blocks the caller's current turn until a matching `reply` arrives (timeout default 60 s, configurable per call).
- **[R9.16]** Asynchronous A2A: `notify` is fire-and-forget; `instruct` requires acknowledgement (see §15.6 for instruct semantics).
- **[R9.17]** **A2A access scope.** An Agent may send A2A to another Agent only when:
  1. Both agents live in the **same Project**.
  2. Both agents have `a2a_enabled = true`.
  3. The caller is invoking from a context (ChatRoom or Workflow run) that the callee is also attached to, OR the callee is configured with `wakeup_config.call_only.enabled = true` at the project level.
  Cross-project A2A is always denied. A2A to agents in soft-deleted projects is denied. Violations return `a2a_forbidden` and are audit-logged.
- **[R9.18]** An agent's configuration may set sampling controls — temperature, top_p, and (where the provider supports it) seed — which are threaded into every provider call for that agent. Unset controls preserve provider defaults. These controls make an agent's output low-variance and reproducible enough to audit (e.g. to compute inter-rater agreement for an LLM-judged scoring agent); they do not guarantee bit-identical output, and seed has no effect on providers without a seed parameter (Anthropic, Gemini).

---

## 10. RAG Subsystem

### 10.1 Ingestion

- **[R10.01]** Supported source formats: `pdf`, `docx`, `md`, `txt` (Q37).
- **[R10.02]** Per-upload limit: 1 GB (shared with chat-room upload limit, §13). Files older than 3 days are auto-deleted from object store.
- **[R10.03]** Parser pipeline:
  - PDF: `pypdf` + OCR fallback (`tesseract`, opt-in per agent).
  - DOCX: `python-docx`.
  - MD / TXT: raw.
- **[R10.04]** Chunking strategy (Q37): user picks per RAG config:
  - **Fixed-size**: `chunk_size_tokens` (default 512), `chunk_overlap_tokens` (default 64).
  - **Semantic**: sentence-aware splitter (`semantic-text-splitter`) with target `max_tokens_per_chunk` (default 512) and `similarity_threshold` (default 0.6).
  - The chunking strategy and its parameters are fixed once the config has any document: they describe the whole corpus, so they may be changed only while the config is empty. After the first document, edits are rejected (no retroactive re-chunking).
- **[R10.05]** Embedding model: choose per RAG config from `openai:text-embedding-3-small`, `openai:text-embedding-3-large`, `gemini:text-embedding-004`, `voyage-3` (if user supplies Voyage key). Keys come from the owning project's Key Groups.
- **[R10.06]** Vectors are stored in Qdrant with collection name `rag_{project_id}` and payload `{doc_id, chunk_idx, agent_ids[]}`. The `rag_{project_id}` collection has a single fixed embedding dimension per project, pinned by the first config to index and enforced against every later config; a config whose embedding model would select a different dimension is rejected (the File RAG counterpart of the graph-config invariant in [R11.19]).

### 10.2 Retrieval

- **[R10.07]** Default top-k = 8. Configurable per agent.
- **[R10.08]** Rerank (optional, Q37): `cohere:rerank-3` or a local `bge-reranker-v2-m3`. User choice per RAG config. If Cohere, requires a user-supplied Cohere key; if local, uses the app's bundled reranker service (CPU inference acceptable at 100 users).
- **[R10.09]** Retrieved chunks are inserted as system-role messages tagged `type:"rag"` immediately before the user's turn.

### 10.3 Permissions

- **[R10.10]** Uploading RAG documents requires Project Owner role.
- **[R10.11]** Documents are scoped per project; they can be shared with multiple Agents in the same Project but never across Projects.

---

## 11. Graph RAG Subsystem

### 11.1 Purpose

Maintain a project-scoped knowledge graph (Neo4j) built incrementally from chat content. Agents can query the graph alongside (or instead of) RAG.

### 11.2 Build flow

- **[R11.01]** Each Graph RAG config declares its own **Key Group** (Q40) — distinct from the consumer agent's Key Group, so graph-builder costs are billed to a separate owner if desired.
- **[R11.02]** Build triggers (Q40) mirror the Agent `wakeup_config`, with one semantic difference: where an Agent's wake-up counts *user* messages, the Graph RAG builder counts **all chat-room messages** (user + agent). Supported triggers:
  - Every N messages in the chat room.
  - Silence of T minutes in the chat room.
  - Manual (`POST /api/graphrag/{id}/build`).
- **[R11.03]** The builder worker consumes the *delta* since the last build:
  1. Gather new messages.
  2. Prompt the builder LLM (via its Key Group) to extract `(subject, relation, object, confidence, evidence_msg_ids)` triples.
  3. Upsert nodes/edges into Neo4j with `project_id` and `graphrag_config_id` labels.
  4. Embed node text into Qdrant (collection `graphrag_{project_id}`) so queries can be hybrid vector+graph.
- **[R11.04]** Each build is transactional across Neo4j and Qdrant using a **two-phase commit with compensation**; a failure does not leave inconsistent state (see §11.2a).
- **[R11.05]** A Concept Map (conversation-derived Graph RAG) is owned by exactly one owner — a chatroom, an agent_group, or a workspace — modelled as typed nullable FK columns with an `owner_kind` discriminator and a CHECK enforcing exactly one non-null, plus a per-kind partial unique index (one Concept Map per owner). The prior 1:1 Agent binding is removed. A polymorphic `owner_id` column is explicitly not used, so real FKs preserve referential integrity and enable graph cleanup on owner deletion ([R11.20]).

### 11.2a Two-phase commit across Neo4j + Qdrant

Because Neo4j and Qdrant are independent systems, a naïve "write both" sequence can leave one committed and the other not. SMAP uses an **ordered 2-phase commit with a deterministic compensation** path:

1. **Prepare.** Extract `(subject, relation, object, confidence, evidence_msg_ids)` triples + node text. Stage them in a local Python `BuildBatch` object; set `graphrag_configs.last_build_state = 'running'`.
2. **Phase 1 — Neo4j.** Open a Neo4j transaction, upsert all nodes/edges, include a `build_id uuid` property on every created/updated row so compensation can identify them. Commit. Set `last_build_state = 'neo4j_committed'`.
3. **Phase 2 — Qdrant.** Upsert the batch into Qdrant with the same `build_id` in the payload. Qdrant upserts are idempotent on `point_id`. On success, set `last_build_state = 'qdrant_committed'` then immediately to `idle`.
4. **Failure in Phase 1** → nothing is committed; set `last_build_state = 'failed'` and surface the error.
5. **Failure in Phase 2** → set `last_build_state = 'failed_compensating'`. A reconciliation worker runs every 60 s scanning rows in this state and:
   - Retries the Qdrant upsert up to 5 times (exp backoff).
   - If all retries fail, it **compensates by rolling back Neo4j**: deletes nodes/edges with this `build_id` that did not exist before the build (pre-build snapshot of `(node_id, version)` is cached in Redis under `graphrag:build:{config_id}:{build_id}`). On successful rollback, `last_build_state = 'failed'`.
- **[R11a.01]** The build lock is a single Redis key `graphrag:lock:{config_id}` with 10-minute TTL, released on completion. Only one build per config runs at a time.
- **[R11a.02]** Admin can reset a stuck config via `POST /api/admin/graphrag/{id}/reset`. The reset first acquires the build lock (`graphrag:lock:{config_id}`, R11a.01), then compensates the two-phase state: it discards any in-flight build by rolling Neo4j back to the pre-build snapshot, deleting the snapshot, and clearing the current-build pointer. On a completed discard it sets `last_build_state = 'idle'`; the outcomes that do not complete are covered below. A default reset (`force=false`) returns 409 if a build or heal is in progress and 5xx (no state change, recovery material preserved) if compensation fails, so it never advertises inconsistent state as healthy (R11.04). An explicit `force=true` overrides lock contention and unsticks the config, but never re-opens reads over an **in-flight build whose rollback did not complete**. When compensation for such a build cannot complete, because the recovery material was missing (`outcome=compensation_unavailable`) or because the rollback itself failed (`outcome=compensation_failed`), the reset records the incomplete outcome (non-null `last_build_error`) and sets `last_build_state = 'recovery_unavailable'`, which is read-blocked but accepted by manual rebuild. Every other reset sets `last_build_state = 'idle'`, including one over a config that was already settled, since no unresolved build exists there to hide. Every reset is audit-logged.

### 11.3 Query

- **[R11.06]** At agent invocation time, the agent's turn triggers a hybrid query:
  - Vector search on graphrag collection → top entities.
  - From each top entity, expand 1–2 hops in Neo4j.
  - Return entities + relations + evidence-message excerpts (max 2 KB total) as a system message tagged `type:"graphrag"`.

### 11.4 Concept Map ownership and layering

- **[R11.07]** `agent_group` is a first-class, project-scoped entity with a member set of Agents (`agent_group_members`). It may own a Concept Map.
- **[R11.08]** The Concept Map delta feed is scoped by owner and deduplicated by message id: `chatroom` → that room's messages; `agent_group` → the union of member agents' room messages (`SELECT DISTINCT`, so a message shared by co-present members is ingested once); `workspace` → that workspace's room messages.
- **[R11.09]** At agent invocation, retrieval draws on **every Concept Map covering the agent in the current room** (its chatroom map, each enabled agent_group map it belongs to, and the enabled workspace map), merged under the 2 KB cap with narrow-scope precedence and entity dedup. The budget is filled narrowest-first: the chatroom map's ranked results fill first, then each enabled agent_group map, then the enabled workspace map; each wider layer contributes only to the remaining budget, and entity dedup keeps the narrowest occurrence.
- **[R11.10]** Privacy default-strict: the chatroom Concept Map layer is enabled by default; agent_group and workspace layers require an explicit `concept_map_enabled` flag on the owner, settable only by Project Owner, and their enablement is audit-logged. No Concept Map ever spans projects.
- **[R11.11]** The Concept Map builder key group is declared on the owning config and validated only for project membership. Because a Concept Map has no single consumer agent (it may be consumed by many agents across layers, and chatroom/workspace owners carry no key group), the [R11.01] builder-vs-consumer distinctness rule does not apply to Concept Maps.
- **[R11.22]** An agent_group Concept Map records, on each relation, the members it came from (`source_member_ids`): the authoring member for a member agent's message, and every group member bound to the room for any other message. Retrieval reads the shared group map across all members by default. The Project Owner may restrict what one member reads to the contributions of chosen members; a restricted member then sees only relations whose members include a chosen one, and only entities reachable through those relations. The record is provenance metadata within the group's trust boundary: group membership is the read boundary, and a restriction only narrows it. Removing an agent from a group revokes its read access on the next retrieval and removes it from every member's restriction.

### 11.5 Knowledge Map — Graph RAG over files (Axis 1)

- **[R11.12]** A Knowledge Map is a designer-authored Graph RAG built from **uploaded documents** (the same kind of sources as §10 file-RAG), not from conversation. It owns its own document corpus (`knowmap_documents`/`knowmap_chunks`, ingested through the shared parser and chunker), independent of any file-RAG config. It is project-scoped with a per-Agent allowlist, mirroring [R10.11]. It rebuilds on document-set change (upload, delete, reprocess) and on explicit designer rebuild, and is never triggered by conversation.
- **[R11.13]** Knowledge Map ingestion reuses the shared document parser (`shared_kernel` `MIME_TO_PARSER`) to obtain document text, extracts triples via a document-oriented extractor, and persists to its own Neo4j subgraph + Qdrant collection (`knowmap_{project_id}`), scoped by its config id.
- **[R11.14]** At agent invocation, an attached Knowledge Map is queried as an Axis-1 system block (`type:"graphrag"` retained) beside file-RAG, independent of any Concept Map.
- **[R11.15]** Knowledge Map and Concept Map are distinct **product** subsystems (separate config, domain, and UI) that reuse a single shared graph **engine** through Protocol seams (Neo4j driver, Qdrant store with a parameterized collection prefix, 2PC runner, one embedding-resolution helper, build-state machine, and the `TripleExtractor` Protocol) plus a neutral shared graph-domain type. Engine plumbing is never forked per subsystem. Graph evidence is a neutral opaque reference token (`evidence_refs`) decoded per subsystem — a message id for conversation-sourced triples, a document chunk reference for file-sourced triples.
- **[R11.23]** A Knowledge Map's per-Agent allowlist is enforced by evidence provenance: each relation and entity records its source `knowmap_document` ids in its `evidence_refs`; at retrieval, a relation is visible to an agent only if **every** one of its source documents is in that agent's allowlist (`knowmap_documents.agent_ids`), and an entity is surfaced only via a visible relation. An empty allowlist grants no access (secure-by-default, mirroring [R10.11]). Evidence excerpts are hydrated from `knowmap_chunks` under the same allowed-document set.
- **[R11.24]** A Knowledge Map's graph is readable via a bounded node/edge query (`GET /api/knowmap-configs/{config_id}/graph`, same degree/confidence capping and `truncated` semantics as the Concept Map graph read) and its build-state transitions are subscribable over a dedicated WebSocket channel (`GET /ws/knowmap/{config_id}`), both gated by project membership — mirroring [R11.17]'s Concept Map graph/build-status read grant, adapted to Knowledge Map's project-membership (not room-ACL) gating since a Knowledge Map has no chatroom owner.
- **[R11.25]** Unlike a Concept Map ([R11.11]), a Knowledge Map has a determinate consumer set — the Agents attached to it via the per-Agent allowlist ([R11.12], [R11.23]) — so the [R11.01] builder-vs-consumer distinctness rule **applies**: a Knowledge Map's builder Key Group must differ from the consumer Key Group of every Agent attached to it. The invariant is enforced on both mutation paths. On the Agent side, an attach or consumer-key change that would collide is rejected. On the Knowledge Map side, a builder Key Group change that would collide with already-attached Agents is accepted and each colliding Agent is automatically **detached** from the map (its `knowmap_config_id` cleared) within the same transaction; every detach is audit-logged with the affected Agent id and reported to the caller.

### 11.6 Ownership authorization and build robustness

- **[R11.16]** Every graph config satisfies an owner→project invariant: the entity named by `owner_id` (chatroom, agent_group, or workspace) lives in the config's project. Enforced at create and update; a violating request is rejected. No graph config spans projects.
- **[R11.17]** A chatroom-owned Concept Map inherits the room's access ACL (§21.1): only principals permitted to read the room may read its graph or subscribe to its build status. agent_group and workspace maps are gated by project membership plus their `concept_map_enabled` opt-in, which is set only by a strict Project Owner (the same authority as [R10.10]).
- **[R11.18]** Concept Map builds extract triples over a bounded message window; an owner delta larger than the window is processed in bounded batches, so an initial build over a large scope (e.g. a workspace) cannot exceed model/embedding limits or silently produce zero triples.
- **[R11.19]** All Concept Maps sharing a project's graph vector collection use a single embedding model/dimension; a config whose builder Key Group would select a different embedding dimension is rejected; the project's collection is pinned to the embedding model of its first config. When several knowledge blocks (File RAG, Knowledge Map, and Concept Map layers) are injected in one turn, their combined size is bounded with narrow-scope precedence.

### 11.7 Graph data lifecycle and temporal Concept Map

- **[R11.20]** Deleting a graph config, or any owner of one (agent, chatroom, workspace, agent_group), purges the config's Neo4j subgraph and Qdrant points as part of the deleting operation (best-effort, audit-logged); a database cascade is never the sole teardown of an external store. A reconciler sweeps the external stores for graph ids no longer present in Postgres.
- **[R11.21]** A Concept Map is a temporal knowledge graph: each entity and relation carries a `first_seen_at` and `last_seen_at` timestamp derived from its source messages' timestamps (first-seen earliest-wins, last-seen latest-wins), and the exact User↔Agent conversation timeline is recoverable from the evidence so an agent can reason about ordering and causality. Concept Map retrieval weights results by recency using a per-config half-life (`recency_half_life_days`, defaulting to a platform setting): an edge's rank is scaled by `exp(-Δt / halflife)` over its `last_seen_at`. Knowledge Maps are non-temporal. (Time-travel / bitemporal "as of date X" queries are a separate future capability.)

---

## 12. MCP Integration

### 12.1 MCP sources (Q38)

1. **Built-in tools** (always available to any agent that enables them):
   - `file`: read/write within the agent's sandboxed workspace directory.
   - `web_search`: a platform-written adapter that calls an external search provider (Brave / Serper / Tavily / Google CSE). The **provider's API key is supplied by the Project Owner** (see §12.4); SMAP does not pay search bills, consistent with the BYO-key business model. If no key is configured on the Project, the tool is unavailable and any agent that lists it as allowed receives a clear error rather than a silent no-op.
   - `code_exec`: executes Python or JavaScript snippets in a sandboxed container (see §12.3).
   - `read_skill`: loads a bound skill's body and file manifest on demand (see §31).
2. **User-provided MCP servers**:
   - **URL**: user supplies a remote MCP endpoint (HTTPS only). SMAP connects over the MCP protocol.
   - **Package**: user supplies an installable MCP server (npm package name, pip package name, or OCI image reference). SMAP builds an ephemeral container on demand.

### 12.2 Agent binding

- **[R12.01]** An agent declares a list of `mcp_servers`, each with `{source, reference, allowlist_of_tools}`.
- **[R12.02]** Each MCP call is a distinct audit entry.

### 12.3 Sandbox design (Recommendation applied, Q38)

**Threat model.** User-provided MCP code is untrusted. Worst cases: exfiltration of platform secrets (API keys, Vault token), SSRF into internal network, crypto-mining, disk exhaustion, privilege escalation.

**Defenses.**

- **[R12.03]** Every user-supplied MCP server runs in an **ephemeral container** with these constraints:
  - Runtime: Docker with **gVisor (`runsc`)** runtime for syscall filtering, or alternatively Kata Containers if gVisor not supported by host kernel.
  - Image: pinned by digest; rebuilt from the declared package at cold start, cached per-agent-version for 24 h, purged on update.
  - User: UID ≥ 10 000, no `root`, no `sudo`, `no-new-privileges`.
  - Filesystem: root is **read-only**, a single 100 MB `tmpfs` at `/workspace`, no volume mounts to host.
  - Network: attached only to `smap_egress_net`, whose only reachable destination is the **Egress Proxy** (see below). DNS resolves only names on the allowlist.
  - Resources: `--memory=512m --cpus=0.5 --pids-limit=128 --ulimit nofile=512`.
  - Lifetime: container is `--rm`, destroyed on agent turn completion. The sandbox's root filesystem is ephemeral. Persistent state for the built-in `file` tool lives on a **per-agent named Docker volume** (`smap-agent-fs-{agent_id}`) mounted at `/workspace` (read-write in the built-in `file` tool's container and in the platform's staging helpers, and **read-only in the `code_exec` kernel**, which needs only to read it); this volume is NOT the tmpfs and NOT the root fs — it is a quota-limited persistent directory (hard quota 100 MB enforced via the `size` volume option on tmpfs or via a dedicated ext4 loopback mount). User-provided MCP containers do NOT receive this mount. The containers that do are the platform's own: the built-in `file` tool, the `code_exec` kernel, and the staging helper that populates `agent-files/` and `skills/` — each of which runs with `network_mode="none"`. The helper that stages `inputs/` mounts the session volume of [R12.03b] instead. When an Agent is soft-deleted, its volume is retained for the 60-day recovery window, then removed by the nightly cleanup.
- **[R12.03a]** The `/workspace/agent-files/` region of an Agent's volume is a **projection** of that Agent's `agent_workspace_files` rows, and `/workspace/skills/` a projection of its bound-skill scripts, not independent state. Each turn that stages either makes the region equal the staged set: a file no longer in the set is removed from the volume, not merely omitted from the Agent's file listing. Reconciliation is authoritative over any cached belief about the volume's contents. The rest of the volume — the `file` tool's own state — is Agent-authored and is never reconciled against a table.
- **[R12.03b]** Per-chatroom execution state (staged attachments `inputs/` and generated artifacts `outputs/`) lives on a per-`(agent, chatroom)` named Docker volume (`smap-agent-session-{agent_id}-{chatroom_id}`) mounted read-write at `/session`, and never on the per-agent volume of [R12.03]. **The guarantee is one of presence, not of information flow:** a chatroom's execution context mounts only its own session volume, so no other chatroom's session state is present in it. That is a property of the mount, which holds whatever code the Agent runs, and it is what makes the guarantee meaningful for `code_exec`, which executes arbitrary code and therefore cannot be confined by a path check. The per-agent volume of [R12.03] remains shared across all of the Agent's chatrooms by design: the `file` tool's state, `/workspace/agent-files/` and `/workspace/skills/` are Agent-scoped, not room-scoped. That shared volume is mounted **read-only** in a chatroom's `code_exec` kernel, so an Agent cannot copy session data onto it and read that data back in another chatroom. Writes to Agent-scoped state go through the `file` tool, whose container is not room-scoped and whose write path cannot create a symlink. The isolation of session state is therefore a property of the mounts on both sides (what is present in a chatroom's context, and what that context may write) rather than of the Agent's behaviour. Session volumes are garbage-collected when their Agent is collected under [R12.03]'s retention rule, or when their chatroom ceases to exist.
- **[R12.04]** **Egress Proxy** is a FastAPI-based HTTPS forward proxy that:
  - Enforces a project-scoped allowlist of hostnames (defaults: empty; Project Owner must add).
  - Blocks all RFC 1918, link-local, loopback, and metadata addresses (169.254/16, GCP/Azure/AWS metadata IPs).
  - Does not forward any `Authorization` header from the sandbox; MCP servers cannot impersonate the platform's own keys.
  - Logs every request with truncated bodies for audit.
- **[R12.05]** Built-in `code_exec` uses the same sandbox but with a curated image (python:3.12-slim + common scientific libs) and the same gVisor policy.
- **[R12.06]** URL-based MCP calls do not use the sandbox but are always routed through the Egress Proxy; the same allowlist applies.

### 12.4 Web Search provider configuration (Decision applied — option B)

- **[R12.07]** The built-in `web_search` tool is a platform-written adapter with a pluggable provider interface. Supported providers in v1: **Brave Search**, **Serper**, **Tavily**, **Google Programmable Search (CSE)**.
- **[R12.08]** Search API keys are **supplied by Project Owners**, never by the platform. Keys are stored using the same envelope-encryption scheme as LLM provider keys (§7.6), in a separate row class (`search_keys`) so they cannot be confused with LLM keys at the API layer.
- **[R12.09]** Per Project, at most one **active** search provider may be configured at any time; switching the provider is a single write that invalidates cache.
- **[R12.10]** If a Project has no active search key:
  - Agents that do **not** list `web_search` in `allowed_tools` are unaffected.
  - Agents that **do** list it receive a structured error (`tool_unavailable: search_key_not_configured`) on invocation. The UI's agent editor flags the mis-config on save as a warning.
- **[R12.11]** Adapter contract. Each provider adapter implements:
  ```python
  class SearchAdapter(Protocol):
      async def search(self, query: str, *, top_k: int, locale: str,
                       freshness: Literal["any","day","week","month","year"]
                       ) -> list[SearchResult]:
          ...
  SearchResult = {"title": str, "url": str, "snippet": str,
                  "published_at": Optional[datetime], "score": float}
  ```
- **[R12.12]** `top_k` default 5, hard max 20. Results are capped at 4 KB total serialized size before being returned to the agent, to prevent context bloat.
- **[R12.13]** Caching. The adapter caches `(provider, query_normalized, top_k, locale, freshness)` → results in Redis for 10 minutes (key `search:{hash}`) to avoid billing duplicate user questions. Cache is scoped per Project; no cross-Project cache hits.
- **[R12.14]** Rate limiting. Per Project, max 60 searches / minute (configurable by Admin) to shield against runaway agents. Exceeding the rate returns `tool_rate_limited`.
- **[R12.15]** All search calls are audit-logged as `mcp.tool_invoked` with `tool="web_search"`, truncated query preview (≤ 256 chars), provider name, HTTP status, result count.
- **[R12.16]** The Proxy's allowlist receives a provider's documented hostname automatically when a search key for that provider is activated for the Project — `api.search.brave.com`, `google.serper.dev`, `api.tavily.com`, or `www.googleapis.com` respectively. The entry is attributed to the activating user and audited as any manual addition is, and a Project Owner may remove it. Hostnames for `hosted_mcp` bindings are not added automatically, because they are operator-supplied; the agent tool list warns when a bound host is absent from the allowlist.

### 12.5 Initial adapter rollout

- **[R12.17]** The v1 release ships **one** adapter implemented end-to-end plus the plug-in framework; the remaining three adapters are thin classes that conform to the same protocol and ship in the same release only after a parity test. The **default adapter to implement first** is tracked as an open item (see §26); the stakeholder selection will be recorded there before implementation begins.

---

## 13. Chat Rooms

### 13.1 Structure

- **[R13.01]** A Project contains **N Workspaces**, 1:N (Q42). Workspaces cannot be nested.
- **[R13.02]** Every Workspace contains **at least one Chat Room** (Q42). Deleting the last Chat Room in a Workspace creates a new default one.
- **[R13.03]** A Workspace can also define workflows (§15) that operate on its chat rooms.

### 13.2 Access modes (Q43)

Five composable flags per chat room:

- `allow_org_members` (project-owned + org-owned only)
- `allow_project_members`
- `allow_member_groups` (§13.2a — admits the members of every Member Group bound to this room)
- `allow_project_owners_only` (overrides all of the above; if true, only Project Owners enter)
- `allow_guest_links` (if true, Guest Link URL is active and shareable)

**[R13.04]** The flags are independently togglable with one exception: `allow_member_groups` and `allow_project_members` are mutually exclusive, and the server refuses with 422 any create or patch whose resulting state sets both. The exception exists because that combination does not merely fail to add meaning — it silently widens a room the operator has just restricted to named groups, which no other pair does. Every other subset is valid. Semantically useless combinations are handled at read time and in the UI rather than by rewriting stored state: `allow_project_owners_only` overrides the other tiers wherever access is evaluated, and the UI disables the tiers it overrides.

### 13.2a Member groups (optional, per project)

- **[R13.28]** A Project may define **Member Groups**: named subsets of its own members, used to scope chat-room visibility below the project level. They are optional, and a project defining none behaves exactly as one defined before this section existed. A Member Group belongs to exactly one Project; a user may belong to any number of groups within a project; only current Project Members may be group members, and losing project membership removes the user from that project's groups.
- **[R13.29]** A chat room may be bound to any number of Member Groups of its parent project. When `allow_member_groups` is set, membership of any bound group satisfies the room's access check for read and for send, exactly as `allow_project_members` does for project membership. Bindings on a room whose `allow_member_groups` is unset grant nothing, and a binding to a deleted group grants nothing.
- **[R13.30]** Project Owners, and Org Owners of the parent Org, reach every room in the project regardless of group binding (R8.08, R5.03). Group membership never narrows an existing grant; it only widens a room that has opted into the tier.
- **[R13.31]** Creating, renaming and deleting a Member Group, changing its membership, and binding it to a room all require capability #14 (Invite/remove Project Member). A Project Member who is not an Owner may read the groups they belong to and those groups' member lists, and must not be able to learn that other groups in the project exist.
- **[R13.32]** Enumeration follows confidentiality. A chat-room listing returns only rooms the caller may read under §13.2; a workspace listing returns only workspaces containing at least one such room; a project listing returns only projects the caller is a member of, projects of Orgs they own, and projects containing at least one such room. A caller must not be able to learn the name or the existence of a room, workspace, or project they cannot open.

### 13.3 Guest links (Q18, Q43)

- **[R13.05]** A Chat Room exposes a permanent URL of form `https://<host>/g/<chatroom_id>/<opaque_token>`.
- **[R13.06]** Opening the URL presents a display-name form. On submission, the server validates the guest token, creates an anonymous guest session, and issues a chatroom-scoped JWT. The visitor enters the chatroom without registration or email verification. Browser identity persistence (via `localStorage browser_id`) enables returning guests to resume their session.
- **[R13.06a]** Anonymous guest sessions are capped at a deployment-configurable limit per chatroom (default 50). Active sessions are counted by `last_seen_at` within a 24-hour window. When the cap is reached, new enrollment returns HTTP 429 with problem type `/guest/cap-reached`.
- **[R13.06b]** A guest session issues a 4-hour access JWT (`token_use: "guest_access"`) and a 7-day httpOnly refresh cookie scoped to the chatroom's refresh endpoint path. Silent refresh extends the session indefinitely while the cookie survives. On full expiry, the guest must re-enter via the guest link.
- **[R13.07]** No expiry, no use cap, no password (explicit stakeholder decision). A guest link can be rotated, which stops the old link admitting new guests ([R6.12]); to revoke a specific guest's access, remove or ban that guest ([R13.07a]), or delete the chat room.
- **[R13.07a]** Those who may manage a room's guest link (matrix row 18) may remove an anonymous guest, which ends that guest session at once: every request, socket and refresh of it is refused, the guest is told they were removed, and their messages remain, labelled as before. They may instead ban the guest, which additionally refuses that session and the browser identity it joined with from re-entering the room until a moderator lifts the ban. A ban is a deterrent, not an identity guarantee: an anonymous guest who changes browser or clears its storage is a new guest, and rotating the link ([R6.12]) is the remedy for a link that has spread. Bans persist past guest-session retention and are listed in the room's settings with an unban action. Every removal, ban, unban and link rotation is audit-logged.

### 13.4 Input (Q44)

- **[R13.08]** Supported input types: text (markdown source), image (`png`, `jpg`, `webp`), and document attachments (`pdf`, `md`, `txt`, `docx`). **No audio** (stakeholder removed voice support).
- **[R13.09]** Single-upload size cap: 1 GB. Rejection at frontend and hard-enforced at gateway.
- **[R13.10]** All attachments are stored in MinIO under `/chat-uploads/{project_id}/{chatroom_id}/{msg_id}/{filename}`. Lifecycle rule deletes objects after 3 days.
- **[R13.11]** Messages keep a pointer to the object and, after expiry, surface the text `[attachment expired]` in the UI.
- **[R13.11a]** The `[attachment expired]` state of R13.11 is reached by a nightly application-side expiry sweep that marks every attachment whose `expires_at` has passed as `EXPIRED` and emits one `attachment.expired` audit event per row. The sweep's horizon and the MinIO bucket lifecycle horizon of R13.10 are required to agree; independently of that agreement, the read path refuses to issue a download link for an attachment whose `expires_at` has passed, regardless of its recorded status.

### 13.5 Output / rendering (Q45)

- **[R13.12]** Supported rendering: **full markdown**, inline **HTML** (stakeholder explicitly allowed), fenced **code blocks** with syntax highlighting, **LaTeX** via KaTeX, **Mermaid** diagrams.
- **[R13.13]** Image embedding via public links is allowed. There is **no domain allowlist** (stakeholder accepted the SSRF tradeoff). A warning banner explains that linked images are fetched by the user's browser, not by the server, so server-side SSRF is inherently impossible.
- **[R13.33]** In room and observer model context, each human message with a stored sender identity carries the same server-derived participant code used by room activity and draft context, followed by a normalized display label when available. Human display labels resolve from the anonymous session label or registered guest's room label, then account display name; login email is not a fallback on this path. A missing or purged name leaves the stored sender's code and a neutral identity label. The system context explains the format, identifies the room creator by code and available label, and states that labels are user-chosen, can coincide, and are not authentication or permission. No creator identity is invented when it is unavailable. Guest identity retains the platform-added guest marker; UI guest badges and label normalization follow the existing rules. Code collisions detected in the observed cohort are marked ambiguous and must not silently merge participants or support a targeted invitation.
- **[R13.34]** Every label reaching a model context — human or agent — is normalised to text that cannot punctuate its container: whitespace runs collapse to a single space and the delimiters the surrounding context uses are removed. A label is user-chosen and lands in line-structured text, so a name carrying a newline opens a line that reads as another participant's turn or as a row of a context block. The guarantee is applied both where a label is written (account display names and room guest labels are normalised at the source) and where it is rendered, because rows written before a source guard existed remain in the datastore and a render must not depend on every historical write path having been correct.
- **[R13.73]** **Time in the agent transcript.** In a room or observer turn, wherever at least 60 seconds separate two consecutive messages in the agent's history, the history carries a platform notice stating how long passed (in whole minutes, or hours and minutes from one hour). The turn's system prompt states the current time in UTC, how long ago the last room message was sent, why the agent was woken (new messages, a period of silence, a participant joining, a mention, or a released observation), and that time notices come from the platform. All of it is computed from server state, and the notices use the room-notice channel's protections, so no participant can produce or imitate them. Headless turns are unaffected.
- **[R13.74]** Normal and observer agents running in a room receive a bounded participant-facts block derived only from verified current presence and human identities in the raw transcript included in that request. The block states its observation time, transcript window, truncation and presence availability; it distinguishes connected state from speaking observed in that window and makes no attendance, attention or whole-class completion claim. It contains at most 100 supplemental rows and 2,000 estimated tokens, is included in context budgeting, and introduces no login-email fallback. Headless turns receive no room roster. Participant codes agree with activity and authorized draft context; group codes remain distinct. Unknown or omitted facts must not be represented as a zero count or proof of nonparticipation.
- **[R13.75]** Teaching example agents include explicit, optional participation-invitation rules using the current room facts in [R13.74]. Invitations are phase-aware, avoid quiet individual-work periods, address at most one identifiable connected participant at a time, rotate away from recently invited people in visible history, and accept silence or declining without penalty. They do not infer attention from presence or participation from a truncated feed. These are pedagogical model instructions, not server-enforced eligibility or cooldown guarantees; observers remain private and use supplied codes.
- **[R13.76]** The peer agent in the three college Chinese-character course packs (CRAT word puzzle, character building, object reinterpretation) deliberately proposes a wrong answer for every third of its own answer proposals, counted from its own earlier messages in the visible room history: a CRAT character that fits two clues but not the third, a character that cannot be built from the given components, or an object use its material or size cannot support. It never says the error was deliberate. Each of those courses' teacher agents tells students at the opening that the AI classmate's ideas may be wrong and that they should judge them, and does not confirm or correct a peer proposal before a student has responded to it. The course designer agents carry these rules into the TA and SA drafts they write. This is prompt guidance, not enforced by the platform; the ratio is approximate.
- **[R13.77]** **Message sides.** In the chatroom feed, a message is placed on the right if and only if the current viewer sent it, with a light accent tint; every other message (other users, guests, agents) is placed on the left. The current viewer is the identity in the access token the client holds: the guest session for a guest token, otherwise the token's subject, including while an admin is impersonating a user. System rows and released observations keep their own full-width layouts.
- **[R13.78]** **Agent bubble colour.** A room binding with role `normal` may carry one bubble colour from a fixed platform palette, or none. It is set per room, so one agent can differ between rooms, and it is shown to every reader of the room, guests included, on that agent's persisted and streaming bubbles. Observer bindings carry no colour: the server refuses to set one, and changing a binding's role to observer clears it. Who may set it is matrix row 29's audience; every change is audit-logged.
- **[R13.79]** **Arrivals in the agent transcript.** A principal's first live connection to a room, counted at most once per principal per room in any 30-minute window, is recorded server-side. Normal and observer room turns show each recorded arrival inside the transcript window as a platform room notice naming the participant's code and label, using the room-notice channel's protections; arrivals of the room creator are omitted. The notice states a connection, not attendance or lateness, and is never shown to humans. Arrival records are bounded, expire, and are absent rather than an error when presence storage is unavailable.
- **[R13.80]** **Final answer only.** An agent's reply, whether streamed or stored, consists only of the provider's final answer. Intermediate commentary a provider marks as such, and reasoning, are never shown in a room. The structure of the provider's final output (item kinds, their marking, and text lengths, never their text) is recorded on the turn's audit entry when the provider reports it.
- **[R13.14]** For HTML: **double sanitization**. On write, the backend sanitizes with `bleach` (Python) using the same allowlist as the frontend; the sanitized result is stored and indexed. On read, the frontend additionally sanitizes with DOMPurify before render. Both layers deny: `<script>`, event handlers (`on*`), `javascript:` / `data:text/html` URIs, `<object>`, `<embed>`, `<iframe>`, `<form>`, `<meta http-equiv="refresh">`. Inline `style` attributes are allowed but CSS is stripped of `url()`, `@import`, and `expression()` to prevent external-resource or script-injection via CSS. Chat exports (R13.17) include only the sanitized form; raw markdown is preserved separately in the JSON manifest.

### 13.6 History (Q46)

- **[R13.15]** Messages are retained for **5 years** from creation by default, platform-wide.
- **[R13.16]** Users (with their permission scope) can **manually delete** messages; deleted messages are removed immediately from both DB and search index.
- **[R13.17]** Users can **export** a chat room's history as Markdown, JSON or PDF. By default the export is a ZIP containing the transcript and an `attachments/` folder. Attachments are regenerated from MinIO if still alive; expired, quarantined, missing or over-budget ones are omitted and noted. Markdown and JSON exports have no message cap. A PDF export is limited to 5,000 messages and is refused up front when the window exceeds it. A user may have one export in progress per room.
- **[R13.18]** Search is **database-only** using PostgreSQL `tsvector` with GIN index on message content. No external search engine. Guest users can search only within rooms they belong to.

### 13.7 Realtime

- **[R13.19]** Clients connect to `WSS /ws/chatroom/{id}` after authenticating. Events pushed:
  - `message.created`, `message.updated`, `message.deleted`
  - `agent.thinking`, `agent.token` (streaming), `agent.finished`
  - `agent.warning` — a non-terminal notice about a turn that is still running (the aggregated
    dropped-skill warning of [R31.08]); distinct from `agent.finished{error}`, which is terminal
  - `agent.progress` — `{agent_id, phase}`, the turn's liveness beacon. Emitted at each named
    boundary of the otherwise silent window between `agent.thinking` and the first `agent.token`
    (`context`, `skills`, `workspace`, `history`, `compacting`), and at each tool-round boundary
    (`tool_round`). Ids and phase only, never content — the room channel is readable by chatroom
    guests who are not project members. Clients re-arm any wedged-turn watchdog on it, and on
    `tool_round` also reset the streaming draft, whose text that round has superseded
  - `presence.joined`, `presence.left`
  - `chatroom.members_changed`: `{chatroom_id}` only; the room's participant roster changed (an
    anonymous guest joined or renamed). Clients refetch the roster. Emitted after commit, only on an
    actual change.
  - `approval.requested`, `approval.resolved`
  - `workflow.state_changed`
- **[R13.20]** Server maintains per-room WebSocket hub. On backend restart, the client reconnects and requests a delta via REST (`GET /api/chatrooms/{id}/messages?since=<id>`).
- **[R13.27]** A turn's reported outcome reflects its durable result, not its last failed step. A turn that has committed a reply reports `completed` and audits `agent.turn_finished`; publishing the WS events and dispatching downstream signals happen after that commit, are best-effort, and never alter the reported outcome or trigger failure-path cleanup. The same holds for a committed skip (`empty_reply`, `no_input`, `knowledge_starved`, `withdrawn`), which reports `skipped`. Each post-commit step fails independently and is logged with a stack trace.
- **[R13.72]** **Re-check before posting.** Before a room or observer turn persists its reply, it checks whether a coalesced follow-up trigger for the same agent and room is queued. If one is, and the turn dispatched no tool outside the read-only set (`read_skill`, `web_search`, `file_search`, `read_drafts`, `present_observation`) and produced no artifacts, the agent is shown its unposted draft together with every message that arrived after its snapshot, and continues the same turn, with its tools, to decide once whether to post the draft, post a revision, or post nothing (`withdrawn`). The re-check consumes the queued trigger, and a wake-up for any message it showed is skipped as `already_covered`; a message it did not show gets a normal follow-up turn. A turn whose first pass had side effects posts its draft and the follow-up runs. If the re-check fails before changing anything, the draft is posted; if the turn lost its lock, was cancelled, or the re-check had already changed something, nothing is posted. In every failure the shown messages are uncovered and the trigger is queued again without displacing a newer one, so they are still answered.

### 13.8 Message edit and deletion rules

- **[R13.21]** **Users** may edit their **own** messages within **5 minutes** of creation. Beyond 5 minutes the message is immutable to the author; only Admin/Project Owner can edit it. All edits preserve the original via a `message_edits` audit row (`id, message_id, old_content, edited_at, edited_by_user_id`) retained until the parent message is hard-deleted.
- **[R13.22]** **Agents** cannot edit their own past messages. An agent wishing to correct itself must send a new message.
- **[R13.23]** **Admin / Project Owner** may edit any message in their scope; edits emit a `message.updated` WS event and an audit row `message.edited_by_moderator`.
- **[R13.24]** Deletion (R13.16) removes the content row and index; edit history for that message is also purged.

### 13.9 Retention purge

- **[R13.25]** Messages older than **5 years** (R13.15) are hard-deleted nightly. Each purge emits an audit event `message.purged_by_retention` with `{chatroom_id, count, oldest_kept_at}`. Associated attachments (if still in MinIO) are likewise deleted. The 5-year window is a platform default and is not user-configurable in v1.

### 13.10 Derived content and deletion

### 13.11 Collaborative Canvas

- **[R13.42]** A Chatroom may have at most one Canvas. The Canvas is created on demand (first access) and follows the chatroom's lifecycle: deleting the chatroom cascade-deletes the canvas, all its objects, and all stored images.

- **[R13.43]** Canvas object types: sticky note, text block, image, freeform drawing, shape, connector. Each object has a position, dimensions, z-index and style metadata.

- **[R13.44]** Canvas access mirrors chatroom access: any principal who can read the chatroom can view the canvas; any principal who can send messages (including guests when `allow_guest_links` is set) can create, edit and delete canvas objects.

- **[R13.45]** Canvas images are stored in MinIO under a dedicated key prefix within the existing chat-uploads bucket, following the same AV scan and MIME allowlist pipeline as chat attachments. Maximum image size: 10 MB. Maximum images per canvas: 50.

- **[R13.46]** Guest canvas mutations are rate-limited per session (default 60 operations per minute). Exceeding the limit returns HTTP 429 with problem type `/canvas/rate-limit-exceeded`.

- **[R13.47]** An AI agent bound to the chatroom may receive a natural-language digest of the canvas content as a system-prompt block, gated by two conditions: (a) the canvas's `expose_to_agents` flag is true (default), and (b) the agent's `may_read_canvas` grant is set on its chatroom binding. The digest is capped at 2 000 characters and is generated from the canvas objects, not from raw coordinate data.

- **[R13.48]** Canvas mutations publish events on the chatroom's WebSocket channel. Other connected clients update their local canvas state on receiving these events. In a later phase, a dedicated WebSocket channel carries CRDT deltas for real-time collaborative editing.

- **[R13.49]** Canvas snapshots persist the full object state and a generated `agent_digest`. Snapshots are created manually by users or automatically on periodic intervals. The most recent snapshot's digest is what the CanvasContextProvider serves to the agent turn.

- **[R13.50]** Every canvas endpoint and WebSocket connection verifies chatroom access. A principal whose room access is revoked is disconnected from both the chatroom and canvas WebSocket channels.

- **[R13.51]** The canvas WebSocket endpoint validates every incoming Yjs update via `pycrdt` before relay. Malformed updates are dropped with a structured error frame. Updates that would push the Yjs document past the 10 MB size cap are rejected. Corrupted CRDT state triggers a server-side reset to the last valid persisted state.

- **[R13.52]** The canvas CRDT document state is persisted to `canvases.crdt_state` (BYTEA) every 30 seconds while at least one editor is connected, and once more when the last editor disconnects. Persistence is debounced: no write occurs if the document is unchanged since the last flush.

- **[R13.53]** At most 10 concurrent WebSocket connections per canvas. The eleventh connection attempt receives a structured close frame (4009, "canvas editor limit reached") and is not admitted.

- **[R13.54]** When a canvas that has `canvas_objects` rows but no `crdt_state` receives its first CRDT WebSocket connection, the server builds a Yjs document from the existing objects, persists it as `crdt_state`, and serves it to the connecting client. After migration, the `canvas_objects` table is treated as a read-only archive for that canvas.

- **[R13.55]** Each connected editor's cursor position, selected elements, display name, and assigned color are broadcast to all other editors on the same canvas via the Yjs awareness protocol. Awareness state is ephemeral and not persisted.

- **[R13.56]** A room creator may grant an agent bound to the chatroom the ability to create, update, and delete canvas objects, via a `may_write_canvas` grant on the chatroom binding. The grant is independent of `may_read_canvas` and records the granting user. Revoking the grant does not delete objects the agent previously created.

- **[R13.57]** An agent with `may_write_canvas` exercises the grant through three built-in runtime tools: `canvas_create_object`, `canvas_update_object`, and `canvas_delete_object`. Each tool accepts a structured JSON input matching the canvas object schema. Tools operate on the CRDT document via `CrdtRelay.inject_elements()` / `update_element()` / `delete_element()` and broadcast changes to connected editors in real time. REST `canvas_objects` are not written. The tools are available only during agent turns in rooms where the grant is set; they are absent from the tool list otherwise. Each tool invocation emits an audit event identifying the agent and the canvas operation.

- **[R13.58]** A canvas object created by an agent carries `created_by_agent_id` (the agent's identity) alongside the existing `created_by_user_id` (the user whose turn triggered the write). The frontend visually distinguishes agent-created objects from user-created ones.

- **[R13.59]** A canvas template is a named, immutable JSON layout definition. Each template has a scope (platform or project), a name, a description, and a `template_data` JSONB column holding objects in the same schema as `canvas_snapshots.snapshot_data`. Platform templates are readable by all authenticated users; project templates are readable by project members.

- **[R13.60]** Applying a canvas template injects its elements into the CRDT document via `inject_elements(replace=true)`, replacing existing content. Legacy templates (REST object format) are converted to Excalidraw element format on apply. No link to the source template is maintained.

- **[R13.61]** A project admin may create a project-scoped template from an existing canvas ("save as template"). The template reads Excalidraw elements from the CRDT document (in-memory relay or persisted `crdt_state`) and stores them in Excalidraw native format. Deleting the source canvas does not affect the template.

- **[R13.62]** Canvas objects with non-null text content are indexed for full-text search via a PostgreSQL tsvector column (`content_tsv`) maintained by a trigger. The index uses the `english` text search configuration. Only `note` and `text` object kinds produce index entries; other kinds have a null tsvector.

- **[R13.63]** Canvas search is scoped to a single chatroom's canvas and respects the same access control as canvas read ([R13.44]). Results are ranked by `ts_rank_cd` and include `ts_headline` snippets. The endpoint returns at most 50 results per query.

- **[R13.64]** A canvas snapshot may carry an optional label (max 200 characters) set at creation time. The label is user-facing text and must be sanitized (stripped of control characters and excessive whitespace).

- **[R13.65]** A user who can send messages in the chatroom may restore any snapshot of that room's canvas. Restoring auto-saves the current canvas state as a new snapshot (labeled "Auto-save before restore") before replacing the current state with the historical snapshot's `snapshot_data`. The restore operation emits a `canvas.snapshot_restored` WebSocket event on the room channel.

- **[R13.66]** Each canvas retains at most 50 snapshots. When creating a new snapshot would exceed the cap, the oldest snapshot (by `created_at`) is deleted before the new one is inserted.

- **[R13.67]** A canvas object may have zero or more comments. Each comment carries plain text content (max 2000 characters), an author (user or guest), and a timestamp. Deleting a canvas object cascade-deletes all its comments.

- **[R13.68]** Any principal who can send messages in the chatroom can create, edit (own only), and delete (own only) canvas object comments. Room creators and org admins may delete any comment. Guest comment mutations are rate-limited per [R13.46].

- **[R13.69]** Comment mutations (create, edit, delete) publish events on the chatroom's room WebSocket channel (`canvas.comment_created`, `canvas.comment_updated`, `canvas.comment_deleted`). Connected clients update the comment list in real time.

- **[R13.70]** Comment text is sanitized server-side before storage: control characters stripped, content capped at 2000 characters, validated at the Pydantic model boundary. No HTML or markdown rendering; comments display as plain text.

- **[R13.71]** Image upload injects an Excalidraw image element into the CRDT document and broadcasts a `canvas.image_added` event carrying the element's `fileId` but no link; each client then requests a short-lived download link of its own for that `fileId`, so one link is never shared by a whole room. The frontend registers the image binary via `excalidrawApi.addFiles()`. Image binary data is never stored in the CRDT document.

### 13.12 Derived content and deletion

- **[R13.26]** **Compaction summaries** (R9.10) are **derived content**: a summary's text is generated from the messages it folds and may reproduce parts of them. Deletion (R13.16, R13.24) removes the message row, its search index entry and its edit history, but does **not** rewrite or remove any summary that folded it — the folded content may persist inside that summary. The UI must disclose this at the point of deletion. **Exception:** the retention purge (R13.25) *does* reach derived copies — every summary whose folded set intersects the purged messages is hard-deleted in the same sweep, so no content survives its retention horizon in derived form. Removal rather than a metadata edit is required because a summary row is itself user-visible (it renders in the room and is included in exports), so anything short of deleting it would leave the derived content readable. Messages the deleted summary folded that are still inside the horizon are unaffected — they were never removed, and a compacting agent re-folds them on its next turn.

---

## 14. Workflow Engine

### 14.1 Model

- **[R14.01]** Stakeholder asked for enterprise-grade flexibility with a visual editor (Q48). The engine is a **hybrid**: nodes are placed on a DAG canvas, but each node is an **FSM sub-unit** that can self-loop and fire events. Concretely: workflows are authored as DAGs of *activities*; each activity is driven by an internal state machine; activities communicate via events on the event bus.
- **[R14.02]** A workflow has nodes of these types: `trigger`, `agent_invocation`, `approval_gate`, `condition`, `instruct`, `subagent_spawn`, `wait_for_event`, `parallel`, `join`, `set_variable`, `end`. The normative definition lives in `docs/workflow.schema.json`; REQUIREMENTS.md must be updated whenever the schema adds or renames a node type.
- **[R14.03]** Workflow definitions are stored as JSON (`workflow.definition_json`). A separate JSON-schema validator ensures integrity.

### 14.2 Visual editor

- **[R14.04]** Frontend uses Vue Flow (`@vue-flow/core`) for the canvas.
- **[R14.05]** Each node type has a Vue component for its configuration panel (prompt, agent selection, branch conditions, timeout, etc.).
- **[R14.06]** The editor supports: drag-and-drop, copy/paste, undo/redo, versionless save (edits are in place per R9.02), linting (unreachable nodes, missing references), and a dry-run simulator that steps through with synthetic inputs.

### 14.3 Execution

- **[R14.07]** A workflow run is started by a trigger (`manual`, `cron`, `message_received`, `a2a_event`, or `wakeup_signal` — the full list matches `trigger_config.trigger_type` in `docs/workflow.schema.json`).
- **[R14.07a]** A workflow run started by a trigger must not be able to satisfy its own trigger condition without bound. The engine propagates the causal chain of workflow ids that led to a trigger signal and refuses to start a run for a workflow already on that chain. Independently, the engine enforces a per-workflow ceiling on trigger-started runs within a rolling window; a run refused by either guard is not started and is recorded in the audit trail with the reason.
- **[R14.08]** The engine maintains a `workflow_run` record with `state: running | waiting | succeeded | failed | cancelled` and a `step_trace` list of activity records.
- **[R14.09]** Agent invocations inside a workflow respect all agent settings (wake-up, key group, context mode, bound skills §31). Workflow-issued invocations are logged with `origin = 'workflow'`.
- **[R14.10]** The trace (Q55) is stored in the DB and visible to Admin + Project Owners in a dedicated **backstage** panel. It is **not** surfaced in the chat room UI. This is enforced server-side on every workflow read endpoint (definition, run, step), not only by hiding the panel.

---

## 15. Wake-up, Approval, Instruct, Sub-Agents

### 15.1 Wake-up configuration (Q49)

Designer wake-up defaults; room layers follow [R15.09]:

```json
{
  "triggers": {
    "every_n_messages": { "enabled": true, "n": 3, "count": "all" },
    "silence_minutes":   { "enabled": true, "t_minutes": 2,
                           "autostop_rounds": 5, "autostop_max_default": 100 },
    "call_only":         { "enabled": false }
  },
  "allow_self_open":     false,
  "self_toggle":         []
}
```

- **[R15.01]** `every_n_messages.n` counts messages in the room, scoped to the room (Q49). By default (`count: "all"`) every message counts, user and agent alike. With `count: "human"` only messages sent by users and guests count; agent replies and released observations do not.
- **[R15.01a]** In `count: "all"` mode, when the N-th message is the agent's own, the firing is deferred to the next message sent by anyone else rather than dropped.
- **[R15.02]** `silence_minutes.t_minutes` starts counting when the room contains at least one connected live user and no room activity is observed for T minutes. Guests who are logged in but not inside the room do not prevent silence (Q49). Room activity means a user or agent message, a participant joining, an activity submission ([R30.17]), or a participant composing a message (a typing indicator started in the room within the last 60 seconds). An activity submission re-arms the clock but is **not** counted by `every_n_messages` ([R15.01]) and does **not** reset the autostop cap ([R15.03]): it is evidence that the room is working, not a turn the room is waiting on. A participant joining means a principal's first live connection to the room, whether or not others are already connected.
- **[R15.03]** `autostop_rounds`: a "round" is an agent message followed by no user message (Q49). After `autostop_rounds` such rounds, the silence trigger stops for the room until a user sends a new message or an activity round starts or ends in the room. A round transition (one that writes its room notice, [R30.45]) resets the count for every binding in the room: it opens a new stage of the class rather than continuing the agent-only exchange the cap exists to stop, and an autonomous class may have no human message to reset it otherwise. A repeated start that changes nothing resets nothing. A turn of an agent that holds activity control in the room ([R30.37]) is not counted while a student (a connected principal other than the room creator) is in the room: that agent is running the class, whose students may work in silence while it alone moves the class on. An observer binding is always counted, and a roster that cannot be read counts the turn.
- **[R15.04]** `autostop_rounds` default and hard cap: default 5, hard cap 100. Values of 0 or below are invalid and resolve to the default; there is no "unlimited" setting.
- **[R15.05]** `allow_self_open = false`: an agent cannot speak first in a room where nobody has yet sent a message (Q49).
- **[R15.05a]** **`call_only` trigger**: when `triggers.call_only.enabled = true`, the agent ignores `every_n_messages` and `silence_minutes` and only wakes when it receives an A2A `call` or `instruct` message targeting it. An agent with all three trigger sub-objects disabled is inert (permanent silence until manually prodded).
- **[R15.05b]** **Guest presence and silence.** For the purpose of `silence_minutes`, a "live user" is any user (including a Guest) who currently has an open WebSocket connection to the Chat Room (`ws:presence:{room_id}` contains their user_id). Users logged in elsewhere but not in this room do not count. When the live-user set becomes empty, the silence timer pauses.

### 15.2 Self-modification of wake-up (Q50)

- **[R15.06]** During a turn with a verified live room binding, an agent may call `update_wakeup({every_n_messages?, silence_minutes?, every_n_messages_enabled?, silence_minutes_enabled?})` to change only that binding's temporary runtime thresholds and the enabled flags allowed by the designer's `self_toggle` policy. Runtime identifies the room and binding incarnation; model arguments cannot select them. The tool cannot change another room, designer defaults or durable human room overrides. A call without a live authorized binding is refused and has no global fallback.
- **[R15.06a]** A runtime toggle is refused when the designer has not allowed the trigger, designer `call_only` is enabled, or the resulting effective configuration would disable every trigger. The agent cannot modify `self_toggle`, `count`, `call_only`, bounds, refresh policy or binding identity. Every accepted toggle is audited with acting agent, room and binding, including an unchanged result; an effective no-op does not change version, timers or mutation events. Current designer policy is enforced again at mutation, retry and effective-config resolution.
- **[R15.07]** Hard bounds enforced server-side: `n ∈ [1, 1000]`, `t_minutes ∈ [1, 1440]`. Out-of-range values are clamped and the clamp is audit-logged.
- **[R15.08]** Platform Admin can also set *soft* per-agent bounds at creation time; self-modification must respect these.

### 15.3 Setting refresh (Q51)

- **[R15.09]** Each live room binding resolves wake-up behavior from current designer defaults, durable human room overrides and temporary agent runtime overrides, in that order and subject to designer-only policy and server bounds. The designer's `refresh_every_hours` starts at the binding's first actual runtime override; later runtime tuning does not postpone it. When due, refresh clears only that binding's runtime layer and clock, preserving human room overrides and other rooms. A changed interval is evaluated against the existing start time. Explicit runtime reset has the same scope; explicit room reset also removes human room overrides. Configuration changes never reset autostop or message count. Disabling the message trigger clears its deferred firing; enabling silence or changing its interval re-arms only that binding's silence baseline. Rebinding creates a new incarnation with no inherited local settings or cadence state.
- **[R15.25]** A current room creator or platform admin may read and change the narrow room wake-up settings without access to the agent's prompt or other configuration. An editor with room access may manage a normal binding; observer binding settings remain restricted by the creator rule in [R28.02]. The room API exposes only permitted wake-up fields, effective values, field sources, binding identity/version and refresh time, and uses optimistic concurrency. Human room changes alter only supplied local fields and remove runtime overrides for those fields; they do not patch the shared Agent or copy runtime drift into designer defaults. Designer-only policies, bounds and call-only authority cannot be relaxed through this surface.
- **[R15.26]** **`on_join` trigger.** A designer may enable `triggers.on_join` for an agent, and a room creator or permitted editor may override it per normal binding ([R15.25]). It is not self-toggleable and is not available to observer bindings. When an arrival other than the room creator's is recorded ([R13.79]) in a room where at least one message exists or `allow_self_open` is true, each normal binding with `on_join` effective and not `call_only` is woken once, 60 seconds later, for all arrivals in that minute. The wake is non-explicit: autostop applies and it does not reset autostop or count toward `every_n_messages`.
- **[R15.27]** **Class start.** A room creator may enable class start for a room with a minimum participant count (1 to 100) and a maximum wait (1 to 60 minutes). The class starts once, when the number of connected human participants other than the room creator reaches the minimum or the maximum wait has passed since the first such participant arrived; the start is recorded on the room and the room creator may reset it to run another class; a reset also reopens a closed class ([R15.30]). At the start, each normal binding whose effective wake-up configuration enables `triggers.class_start` and is not `call_only` is woken with a platform notice stating only the connected count. The wake is explicit: it bypasses autostop and `allow_self_open`, is not counted by `every_n_messages`, and neither resets autostop nor counts as an autostop round. Unavailable presence counts as not started.
- **[R15.28]** **Activity wakes.** When an active activation reaches its deadline ([R30.46]), and when a valid submission to an active individual activation, or a participant's departure from the room, leaves no connected human participant other than the room creator without a valid submission to it, the platform wakes, once per activation and per event, each binding in the room whose activity grant ([R30.37]) allowlists the activation's type, with a platform notice stating only the activity name and counts. For this count a participant whose last connection to the room closed within the last 30 seconds, and who has not reconnected, is still connected, so a departure takes effect when that window ends. Both wakes are explicit: they bypass autostop, are not counted by `every_n_messages`, and neither reset autostop nor count as autostop rounds. Neither ends the activation. Unavailable presence produces no completion wake. A valid submission to an active activation, individual or group, also wakes those bindings, at most once per activation in any 20-second window, at the end of that window, with a platform notice stating only the activity name, the number of valid submissions in the window and in the activation; this wake is explicit on the same terms, is not sent for a submission that produced the completion wake, and does not run in a closed room. When a game turn passes to a seated agent, that agent is woken with a platform notice; this wake is explicit on the same terms. When the game of an active game activation ends because every rack is empty or because it stalled, the platform wakes those bindings once per activation with a platform notice stating only the activity name and how the game ended; this wake is explicit on the same terms and does not end the activation. A game that ends because the activation's time limit passed is covered by the deadline wake.

- **[R15.29]** **Creator message wake.** A message the room creator sends wakes, for that message, each normal binding in the room that is not `call_only` and whose activity grant ([R30.37]) allowlists at least one activity type, whether or not its `every_n_messages` trigger fired; the turn is told the room creator woke it. The wake takes the place of that binding's `every_n_messages` wake for the same message and yields to an @mention of it. The message still counts toward `every_n_messages` and resets autostop like any user message; the wake is non-explicit, so autostop and the binding's live incarnation still gate it. A failed check wakes nothing beyond the message's other triggers.
- **[R15.30]** **Class close.** A room records at most one close per class. It is set by a binding holding an activity grant ([R30.37]) through the `close_class` tool, or by the room creator, whether or not class start is enabled; the room creator may reopen it, and a class start reset ([R15.27]) also reopens it. While a room is closed, no automatic trigger runs a turn for any of its bindings, including every-N, silence, on_join, class start, activity and creator message wakes and their coalesced follow-ups; an @mention and a release ([R28.07]) still run. A closed room does not start a class. Closing ends no activation. When an explicit trigger and an automatic one coalesce into one follow-up turn, the follow-up runs as the explicit trigger.

### 15.4 Approval (Q52)

- **[R15.10]** An Approval Gate node declares:
  - `mode`: `single | majority | consensus`
  - `approvers`: list of agent ids
  - `leader_agent_id`: required; fallback authority for timeout or no-consensus
  - `timeout_seconds`: mandatory; integer 1..86400
- **[R15.11]** `single`: if the leader approves, passes; else fails.
- **[R15.12]** `majority`: > 50 % of listed approvers must approve. Ties are broken by the leader.
- **[R15.13]** `consensus`: all approvers must propose, debate, and converge on the same verdict. If not converged by `timeout_seconds`, the leader's verdict wins.
- **[R15.14]** Approver agents consume tokens from **their own** Key Group (Q52: "whoever owns the key"). The leader agent's Key Group covers the final decision announcement.
- **[R15.10a]** Only an agent with `workflow_capabilities.can_approve = true` may be named as an approver or leader of an Approval Gate. A gate naming any agent without the capability is rejected in full; approvers are never silently dropped, since that would change the tally denominator defined by `[R15.12]` and `[R15.13]`.
- **[R15.24]** An orchestration record that names a chat room — an approval gate bound to a room, an agent instance running in one — is readable by exactly the principals who may read that room under §13.2, evaluated by the same room access check. A record that names no chat room is backstage and follows [R14.10]. A record whose room has been deleted names no room and is therefore backstage. Listings omit records the caller may not read rather than refusing the whole request, and disclose nothing about what was omitted.

### 15.5 Instruct (Q53)

- **[R15.15]** An instructed agent **cannot refuse**. The instruction is enqueued into its A2A inbox with `type = instruct`.
- **[R15.16]** **Loop detection (Recommendation applied):**
  - Every instruction carries a `chain_id` (uuid) and a `path` array of agent ids traversed so far.
  - When an agent is about to dispatch an instruction to agent X:
    1. Reject if `X in path` → cycle detected. Return error to the issuing agent and audit log.
    2. Reject if `len(path) >= max_chain_depth` (platform default 5, configurable at project level up to 20).
    3. Reject if the issuing agent has exceeded `max_instructions_per_wakeup` (default 5) within
       the current **issuing window**. The issuing window is the agent's wakeup for a
       wakeup-originated instruct, and the **workflow run** for a workflow-originated instruct
       (which has no wakeup). This bounds a workflow loop body that issues an instruct each
       iteration.
  - The chain has a hard wall-clock budget (`max_chain_seconds`, default 120); if exceeded, the root workflow_run is aborted.
- **[R15.17]** Instruction audit records include `chain_id`, `path`, `issuer`, `target`, `payload_hash`, `result`, `chain_depth_at_issue`.

### 15.6 Sub-agents (Q54)

- **[R15.18]** An agent with `workflow_capabilities.can_create_subagent = true` may call `spawn_subagent(parent_agent_id, task_description)`. The sub-agent inherits the parent's Key Group.
- **[R15.19]** **Recursion depth is exactly 1**: sub-agents cannot spawn sub-sub-agents. Attempt raises an error and is audit-logged.
- **[R15.20]** `max_subagents_alive_simultaneously` is configurable per parent agent (default 3, hard cap 20).
- **[R15.21]** Life cycle: a sub-agent exists only for its task. On task end (completion or error), its runtime state and ephemeral context are purged. Sub-agents are persisted as ephemeral rows in `agent_instances` for audit purposes and deleted after 30 days.
- **[R15.22]** **Sub-agent configuration inheritance** (from parent agent):

  | Field | Inherited? | Notes |
  |---|---|---|
  | `key_group_id`            | ✓ (enforced) | Usage accrues to the parent's key owner. |
  | `system_prompt`           | ✓ | Parent's prompt forms the sub-agent's base. The spawn task description is appended as a user-role message. |
  | bound skills (§31)        | ✓ | Inherited whole; actual bindings resolve at runtime under the parent's agent id, as `mcp_servers` already do. Agent-scoped skills included — a sub-agent runs as its parent's agent, so no carve-out is expressible. |
  | `model_hint`              | ✓ | Same provider chain. |
  | `a2a_enabled`             | ✗ (forced `false`) | Sub-agents cannot initiate A2A to prevent fan-out loops. |
  | `mcp_servers`             | ✓ | Same toolset, same egress allowlist. |
  | `rag_config_id`           | ✗ (forced null) | Sub-agents operate on task context only. |
  | `graphrag_config_id`      | ✗ (forced null) | Same reason. |
  | `context_mode` + cap      | ✓ | Same compaction rules. |
  | `wakeup_config`           | ✗ | Sub-agents respond to exactly one task and end; wake-up is not applicable. |
  | `workflow_capabilities.can_create_subagent` | ✗ (forced `false`) | Enforces depth = 1 (R15.19). |
  | `workflow_capabilities.can_instruct, can_approve` | ✗ (forced `false`) | Sub-agents do only the delegated task. |
- **[R15.23]** **Usage attribution for sub-agents.** `key_usage_events.agent_id` stores the sub-agent's ephemeral id, and a new column `parent_agent_id FK agents NULL` aggregates cost to the parent for dashboard display. Billing (API provider side) always lands on the parent's Key Group owner since the keys themselves are inherited.

---

## 16. Admin Console

Admin (platform operator, Q17) has a dedicated `/admin` area.

- **[R16.01]** View any Org, Project, Workspace, Chat Room, Key metadata, Agent configuration, Workflow run, Audit log, Usage report.
- **[R16.02]** Ban/unban user by id or email; ban/unban IP range; the ban list is consulted by the rate-limit middleware.
- **[R16.03]** Soft-delete any user; hard-delete (after 60-day grace) any user.
- **[R16.04]** Impersonation for support: "view as" (read-only) per-user session, always audit-logged.
- **[R16.05]** Admin **never** sees API key plaintext (R7.15) even via Admin tools.
- **[R16.06]** Admin UI surfaces workflow traces, sub-agent chains, instruction chains, approval histories.

---

## 17. Audit Logging (Q56)

### 17.1 Scope (Recommendation applied)

The system records a structured event for every action in the following categories. All events are JSON with common fields `{id, actor_user_id, actor_ip, action, resource_type, resource_id, metadata, created_at, session_id, request_id}`.

| Category | Example actions |
|---|---|
| Auth | `auth.login.success`, `auth.login.failed`, `auth.logout`, `auth.password_reset_requested`, `auth.password_changed`, `auth.email_changed`, `auth.email_verified`, `auth.session_revoked`, `auth.oauth.login.success`, `auth.oauth.provisioned`, `auth.oauth.account_linked`, `auth.oauth.account_unlinked`, `auth.oauth.login.rejected` |
| User lifecycle | `user.created`, `user.deleted`, `user.banned`, `user.unbanned`, `user.impersonated_begin`, `user.impersonated_end` |
| Org | `org.created`, `org.deleted`, `org.restored`, `org.member_invited`, `org.member_removed`, `org.owner_promoted`, `org.owner_demoted` (blocked for Original Creator) |
| Project | `project.created`, `project.deleted`, `project.restored`, `project.member_invited`, `project.member_removed` |
| Keys | `key.uploaded`, `key.test_success`, `key.test_failed`, `key.deleted`, `key.carried_into_project`, `key.withdrawn_from_project`, `key.usage_threshold_hit`, `key.rotation_triggered`, `key.retry_exhausted` |
| Search keys | `search_key.uploaded`, `search_key.test_success`, `search_key.test_failed`, `search_key.activated`, `search_key.deactivated`, `search_key.deleted` |
| Agents / RAG / GraphRAG / MCP | `agent.created`, `agent.edited`, `agent.deleted`, `rag.document_uploaded`, `rag.indexed`, `graphrag.build_started`, `graphrag.build_finished`, `mcp.tool_invoked` (with tool name + truncated args), `mcp.egress_blocked` |
| Skills (§31) | `skill.created`, `skill.updated` (body hash before/after), `skill.deleted`, `skill.restored`, `skill.copied`, `skill.bundle_imported`, `skill.exported`, `skill.bound`, `skill.unbound`, `skill.file_created`, `skill.file_updated`, `skill.file_deleted`, `skill.resolution_failed` (turn-time containment or requirement failure) |
| Chat | `chatroom.created`, `chatroom.deleted`, `message.sent`, `message.deleted`, `message.exported`, `attachment.uploaded`, `attachment.expired`, `guest.joined` |
| Workflow | `workflow.created`, `workflow.edited`, `workflow.run_started`, `workflow.run_finished`, `workflow.step_started`, `workflow.step_finished`, `workflow.step_failed`, `approval.requested`, `approval.resolved`, `approval.forbidden`, `instruct.issued`, `instruct.rejected_loop`, `instruct.forbidden`, `subagent.spawned`, `subagent.destroyed`, `subagent.depth_exceeded` |
| Admin | `admin.ban_user`, `admin.unban_user`, `admin.delete_user`, `admin.restore_resource`, `admin.view_as_started`, `admin.view_as_ended` |

- **[R17.01]** Retention: **365 days**. After retention, rows are deleted nightly.
- **[R17.02]** Visibility: **Admin only** (Q56). No other role sees audit logs.
- **[R17.03]** Message-send events store metadata only: sender, room, byte size, hash of content; **not** the content (content is available in `messages` table). `mcp.tool_invoked` stores a truncated arg preview (≤ 1 KB) after **secret redaction**: any JSON key matching the case-insensitive regex `^(authorization|api[_-]?key|secret|password|token|bearer|private[_-]?key|cookie|session)$` has its value replaced with `"<redacted>"` before logging. String values whose content matches known secret shapes (e.g., `sk-ant-…`, `sk-…` ≥ 40 chars, PEM headers) are likewise redacted regardless of the key name.
- **[R17.04]** Audit writes are **append-only** at the DB level via a trigger that denies UPDATE/DELETE except by a nightly retention job.

---

## 18. Notifications

- **[R18.01]** Channel: **in-app UI only** (Q29, Q58). No email, no webhook, no Slack in v1.
- **[R18.02]** Events that trigger a notification:
  - Key usage hit 80 % of any hourly limit (to users with usage-view permission).
  - Key test failed at upload or on retest.
  - Org/Project invitation received.
  - Approval requested to you (if you are a human approver — note: v1 approvals are agent-only per §15.4, so this is reserved for future).
  - Admin ban reason (visible on next login to the banned user for 1 rendering, then hidden).
- **[R18.03]** Delivery: persisted in `notifications` table + pushed through the user's WebSocket presence channel (`/ws/user/{id}`). Bell badge reads unread count.

---

## 19. Rate Limiting & Abuse

- **[R19.01]** Every HTTP endpoint **requires authentication** (Q57). Exceptions: `/api/auth/register`, `/api/auth/login`, `/api/auth/request-password-reset`, `/api/auth/verify-email`, `/api/auth/google/authorize`, `/api/auth/google/callback` — all rate-limited aggressively.
- **[R19.02]** Global middleware enforces (per-user-id AND per-IP) sliding-window rate limits stored in Redis:
  - Auth endpoints: 10 req / min / IP.
  - Chat send: 60 msg / min / user.
  - File upload: 10 req / min / user.
  - Other endpoints: 300 req / min / user.
- **[R19.03]** WS connections: max 5 concurrent per user; excess connections are refused.
- **[R19.04]** Admin can tune defaults via a `rate_limit_policies` table at runtime.
- **[R19.05]** Banned users/IPs are short-circuited at the earliest middleware layer (403).
- **[R19.06]** Rate-limit responses use **HTTP 429** with headers `Retry-After`, `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`. Body is RFC 7807 problem+json with `type = https://smap.local/problems/rate-limited`.

---

## 19a. Web Security, Transport, and Trust Boundaries

This chapter consolidates cross-cutting security controls that apply to every HTTP and WS endpoint.

### 19a.1 Transport

- **[R19a.01]** HTTPS only. Nginx terminates TLS.
- **[R19a.02]** TLS configuration: TLS 1.2 minimum, TLS 1.3 preferred; only AEAD cipher suites (`TLS_AES_128_GCM_SHA256`, `TLS_AES_256_GCM_SHA384`, `TLS_CHACHA20_POLY1305_SHA256`, ECDHE+AES-GCM). No 3DES, no CBC, no RC4, no TLS renegotiation, no compression.
- **[R19a.03]** Certificates are operator-managed (Let's Encrypt via certbot, or internal CA). Private keys never committed to Git; placed in the host-side `/etc/smap/tls/` with mode 0400.
- **[R19a.04]** HSTS: `Strict-Transport-Security: max-age=31536000; includeSubDomains; preload`. (Operators must confirm they want preload before first production deploy.)

### 19a.2 Response security headers

Emitted by Nginx for all HTML responses and echoed by the backend for all JSON responses where applicable:

| Header | Value |
|---|---|
| `Content-Security-Policy` | `default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; font-src 'self' data:; connect-src 'self' wss:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'` |
| `Strict-Transport-Security` | see R19a.04 |
| `X-Content-Type-Options` | `nosniff` |
| `X-Frame-Options` | `DENY` |
| `Referrer-Policy` | `strict-origin-when-cross-origin` |
| `Permissions-Policy` | `camera=(), microphone=(), geolocation=(), payment=()` |
| `Cross-Origin-Opener-Policy` | `same-origin` |
| `Cross-Origin-Resource-Policy` | `same-origin` |

- **[R19a.05]** `img-src https:` is intentionally broad because agents produce markdown with public-link images (R13.13). Other directives stay tight to limit XSS damage if sanitization fails.
- **[R19a.06]** The CSP is applied in **report-only** mode during beta behind a `SMAP_CSP_REPORT_ONLY` env flag, with reports posted to `/api/csp-report`. Enforcing mode is the default for production.

### 19a.3 CORS

- **[R19a.07]** Default topology: frontend and API served from the same origin via Nginx. CORS is not needed and the backend sets `Access-Control-Allow-Origin` to the same-origin request's `Origin` with an allowlist of exactly one entry (the configured public origin).
- **[R19a.08]** Cross-origin is explicitly unsupported in v1. Operators who want split origins must configure the allowlist themselves; CSRF risk must be re-evaluated in that case.

### 19a.4 CSRF

- **[R19a.09]** Tokens are carried in `Authorization: Bearer <access_token>` (never in cookies). This makes traditional form-based CSRF inapplicable. Any future cookie-based auth (e.g., for SSR) must introduce double-submit CSRF tokens — out of v1 scope.

### 19a.5 Trusted proxy / client-IP resolution

- **[R19a.10]** The backend trusts `X-Forwarded-For` **only when** the immediate peer's address is in the configured `TRUSTED_PROXIES` CIDR list (defaults: `127.0.0.0/8`, the Docker bridge subnet, and the operator-configured front-proxy subnet). Untrusted peers' `X-Forwarded-For` is ignored; the peer's own address is used as `actor_ip`.
- **[R19a.11]** The trusted-proxy parser takes the **right-most** address in `X-Forwarded-For` that is NOT itself a trusted proxy, so an attacker cannot spoof the left-most entry.

### 19a.6 Abuse / automation

- **[R19a.12]** Registration (`POST /api/auth/register`) requires a CAPTCHA token verified server-side (R6.01). The CAPTCHA provider's public/private keys live in Vault KV (`secret/smap/config/captcha`).
- **[R19a.13]** Admin may set an email-domain allowlist or denylist in runtime config to block disposable-mail signups.

### 19a.7 Browser file delivery

- **[R19a.14]** Browser-facing files are served only through `/api/files/{ticket}`. Tickets are HMAC-signed, expire within 15 minutes, and name a bucket on an allowlist. Every response carries `Content-Security-Policy: sandbox` and `nosniff`. A storage-plane URL is never returned to a client.

---

## 20. Non-Functional Requirements

- **[R20.01]** Concurrency: sustain 100 heavy users, p95 end-to-end (excluding LLM roundtrip) ≤ 500 ms for API calls, ≤ 200 ms for WS event dispatch.
- **[R20.02]** Horizontal scalability: FastAPI nodes are stateless; session/rate-limit state in Redis; scaling is linear by adding backend replicas behind Nginx.
- **[R20.03]** Resource footprint (reference: single 16-core / 32 GB host): PG 4 GB, Redis 2 GB, Neo4j 4 GB, Qdrant 4 GB, MinIO 4 GB, Vault 1 GB, backend 8 GB, remainder headroom.
- **[R20.04]** Startup: `docker compose up` brings the full stack to ready state in ≤ 3 minutes on a warm host.
- **[R20.05]** i18n: all user-facing strings wrapped in translation helpers; English locale in v1; structural readiness for any number of locales (Q59).
- **[R20.06]** Timezone: all timestamps in UTC at storage; the frontend renders in the user's browser timezone.
- **[R20.07]** Browser support: last 2 stable versions of Chrome, Edge, Firefox, Safari. Mobile: iOS Safari 15+, Chrome Android 110+.
- **[R20.08]** Accessibility: WCAG 2.1 AA target on core flows (login, chat, agent list).
- **[R20.09]** Backup / DR: **out of scope** (Q61). The operator is expected to snapshot Postgres / Neo4j / Qdrant / MinIO volumes externally.
- **[R20.10]** No public API (Q62).

---

## 21. Data Architecture

### 21.1 PostgreSQL schema (summary — abridged types)

All tables use `id uuid primary key default gen_random_uuid()` unless noted. All time columns are `timestamptz default now()`. Soft-delete tables have `deleted_at timestamptz null`. Tables that are mutable via PATCH with `If-Match` include a `version int not null default 1` column incremented on every UPDATE via a trigger.

#### 21.1.0 Entity → Table coverage matrix

Confirms every domain concept defined elsewhere in this document has a persistence location. "Redis" / "Neo4j" / "Qdrant" / "MinIO" / "Vault" entries indicate storage outside PostgreSQL.

| Domain concept | Table / Store | Defined in |
|---|---|---|
| Individual account | `users` | §6 |
| Platform Admin marker | `admins` | §16, §22.13 |
| Auth refresh session | `sessions` | §6.03 |
| Access-token denylist | Redis `jti_denylist:{jti}` | §6.03 |
| Password reset token | `password_reset_tokens` | §6.05 |
| Email verification token | `email_verify_tokens` | §6.02 |
| IP ban list | `ip_bans` | §6.13 |
| Admin view-as session | `admin_impersonation_sessions` | §16.04 |
| Organization | `orgs` | §8 |
| Org membership + Original-Creator flag | `org_members` | §5, §8 |
| Original-Creator transfer request | `original_creator_transfers` | §8.5 |
| Project (Individual- or Org-owned) | `projects` | §5, §8 |
| Project membership | `project_members` | §8.3 |
| Invite (Org or Project) | `invites` | §6.2, §22.2a |
| LLM / embedding / rerank API Key | `api_keys` | §7 |
| Key carried into Project | `key_projects` | §7.3 |
| Key Group | `key_groups` | §7.4 |
| Key Group member (ordered, with rotation + limits) | `key_group_members` | §7.4 |
| Key usage event | `key_usage_events` (+ `key_usage_daily` for > 13 mo) | §7.5 |
| Search-provider key (BYO) | `search_keys` | §12.4 |
| Search result cache | Redis `search:{hash}` | §12.4 R12.13 |
| Agent definition | `agents` | §9 |
| Agent MCP server binding | `agent_mcp_servers` | §12 |
| Agent per-instance runtime row (incl. sub-agent) | `agent_instances` | §15.6 |
| MCP project egress allowlist | `mcp_egress_allowlist` | §12.3 |
| Built-in `file` tool persistent volume | Docker volume `smap-agent-fs-{agent_id}` | §12.3 (R12.03) |
| A2A inbox | Redis Stream `a2a:agent:{agent_id}` | §9.4 |
| Skill definition | `skills` | §31 |
| Skill bundled file | `skill_files` (bytes in MinIO `skill-bundles`) | §31 |
| Agent↔skill binding | `agent_skills` | §31 |
| RAG config | `rag_configs` | §10.1 |
| RAG source document | `rag_documents` (source bytes in MinIO) | §10.1 |
| RAG chunk (text + vector ptr) | `rag_chunks` + Qdrant `rag_{project_id}` | §10.1 |
| Graph RAG config | `graphrag_configs` | §11 |
| Graph RAG nodes & edges | Neo4j `:Entity` + `:REL` | §11, §21.3 |
| Graph RAG entity embedding | Qdrant `graphrag_{project_id}` | §11.2a |
| Graph RAG build lock | Redis `graphrag:lock:{config_id}` | §11a.01 |
| Workspace | `workspaces` | §13.1 |
| Chat Room | `chatrooms` | §13 |
| Chat Room ↔ Agent binding | `chatroom_agents` | §13.1 |
| Chat Room Guest membership | `chatroom_guests` | §13.3 |
| Chat message | `messages` | §13 |
| Message edit history | `message_edits` | §13.8 |
| Chat attachment | `message_attachments` (bytes in MinIO `chat-uploads`) | §13.4 |
| Workflow definition | `workflows` | §14 |
| Workflow run | `workflow_runs` (+ `workflow_runs_archive` > 90 d) | §14.3 |
| Workflow step trace | `workflow_steps` | §14.3 |
| Approval gate instance | `approvals` | §15.4 |
| Approval vote | `approval_votes` | §15.4 |
| Instruction (with chain / loop detection) | `instructions` | §15.5 |
| Notification | `notifications` | §18 |
| Audit log | `audit_logs` | §17 |
| Rate-limit counter | Redis `ratelimit:{scope}:{key}:{window}` | §19, §21.2 |
| Rate-limit policy config | `rate_limit_policies` | §19.04 |
| tus resumable upload state | tus-library-managed in MinIO `tus-state/` | §22.15 |
| WebSocket presence | Redis `ws:presence:{room_id}`, `ws:user:{user_id}` | §13.7, §21.2 |
| Provider-secret encryption DEK wrap | Vault Transit `smap-provider-secret` | §7.6 |
| Guest-link signing key | Vault Transit `smap-guest-link` | deploy/vault/README |
| Platform service config (SMTP, CAPTCHA, etc.) | Vault KV `secret/smap/config/*` | deploy/vault/README |
| JWT signing key | Vault Transit `smap-jwt-sign` (RS256, with `kid` rotation) | §6.03 |
| Operational logs | stdout (JSON), host-managed | operations §1 |


```sql
-- Identity
users                   (id, email citext, password_hash, email_verified bool,
                         status enum('active','pending','banned','deleted'),
                         banned_reason text null, banned_at, deleted_at,
                         last_login_at, created_at,
                         -- email is unique only among live accounts; soft-deleted
                         -- accounts keep their row for audit but free the address
                         -- for re-registration.
                         UNIQUE (email) WHERE deleted_at IS NULL)
ip_bans                 (cidr cidr, reason text, banned_at)
sessions                (id, user_id, refresh_token_hash, created_at, last_used_at,
                         user_agent, ip_inet)
password_reset_tokens   (id, user_id, token_hash, expires_at, used_at)
email_verify_tokens     (id, user_id, token_hash, expires_at, used_at)

-- Tenancy
orgs                    (id, name citext, creator_user_id FK users,
                         version int not null default 1,
                         created_at, deleted_at,
                         -- Org name is globally unique among live orgs; soft-deleted
                         -- rows keep their name for audit but the name is free for reuse
                         -- after hard-delete.
                         UNIQUE (name) WHERE deleted_at IS NULL)

org_members             (org_id FK, user_id FK, role enum('owner','member'),
                         is_original_creator bool, joined_at,
                         UNIQUE(org_id, user_id),
                         -- exactly one original creator per Org
                         EXCLUDE USING btree (org_id WITH =) WHERE (is_original_creator))

-- Polymorphic ownership split into two nullable FKs with a CHECK so integrity
-- is enforced at the DB level (no orphan projects possible).
projects                (id, owner_user_id FK users NULL, owner_org_id FK orgs NULL,
                         name,
                         version int not null default 1,
                         created_at, deleted_at,
                         CHECK ((owner_user_id IS NOT NULL) <> (owner_org_id IS NOT NULL)),
                         UNIQUE (owner_user_id, name) WHERE deleted_at IS NULL,
                         UNIQUE (owner_org_id,  name) WHERE deleted_at IS NULL)

project_members         (project_id FK, user_id FK, role enum('owner','member'),
                         joined_at,
                         UNIQUE(project_id, user_id))

-- Keys
-- provider enum aligned with §7.1: voyage for embedding only, cohere for rerank only.
-- Capability validation is done at Key Group / RAG-config attach time in application.
api_keys                (id, owner_user_id FK users,
                         provider enum('claude','openai','gemini','voyage','cohere'),
                         name, ciphertext bytea, nonce bytea, dek_wrapped bytea,
                         ciphertext_hmac bytea,
                         masked_preview text, test_status enum('ok','failed','untested'),
                         test_error text null, last_test_at, created_at, deleted_at)
key_projects            (key_id FK, project_id FK, carried bool default true,
                         added_by_user_id FK users, added_at,
                         PRIMARY KEY(key_id, project_id))
key_groups              (id, project_id FK, name, created_at, deleted_at)
key_group_members       (group_id FK, key_id FK, priority int,
                         rotate_on_error_codes int[],
                         rotate_on_token_quota bool,
                         retry_on_error bool,
                         retry_initial_delay_ms int, retry_multiplier numeric,
                         retry_max_delay_ms int, retry_max int, retry_jitter_pct int,
                         max_input_tokens_per_hour bigint null,
                         max_output_tokens_per_hour bigint null,
                         max_requests_per_hour int null,
                         UNIQUE(group_id, key_id),
                         UNIQUE(group_id, priority))

-- Usage
key_usage_events        (id bigserial, key_id FK, agent_id FK null,
                         parent_agent_id FK agents NULL,  -- §15.23 rollup
                         chatroom_id FK null,
                         input_tokens int, output_tokens int, request_ms int,
                         http_status int, error_code text null, at timestamptz)
-- partitioned monthly; older than 13 months aggregated to key_usage_daily

-- Agents
agents                  (id, project_id FK, name, model_hint, key_group_id FK,
                         system_prompt text,
                         rag_config_id FK null, knowmap_config_id FK null,
                         context_mode enum('general','compact'),
                         context_token_cap int null,
                         skill_index_token_cap int null,
                         a2a_enabled bool,
                         wakeup_config jsonb, workflow_capabilities jsonb,
                         version int not null default 1,  -- optimistic lock, §E9
                         created_at, deleted_at,
                         UNIQUE (project_id, name) WHERE deleted_at IS NULL)
agent_mcp_servers       (id, agent_id FK, source enum('builtin','url','package'),
                         reference text, allowed_tools text[], config jsonb)

-- Skills (§31)
skills                  (id, scope enum('agent','project','org','platform'),
                         agent_id FK null, project_id FK null, org_id FK null,
                         name text, description text, body text,
                         requires text[], allowed_tools text[], license text null,
                         extra_frontmatter jsonb not null default '{}',
                         source enum('authored','imported'),
                         bundle_sha256 char(64) null, body_sha256 char(64),
                         created_by FK, version int not null default 1,  -- optimistic lock, §E9
                         created_at, updated_at, deleted_at,
                         CHECK (exactly one owner FK matches scope; platform has none),
                         UNIQUE (agent_id, name)   WHERE deleted_at IS NULL,
                         UNIQUE (project_id, name) WHERE deleted_at IS NULL,
                         UNIQUE (org_id, name)     WHERE deleted_at IS NULL,
                         UNIQUE (name) WHERE scope = 'platform' AND deleted_at IS NULL)
skill_files             (id, skill_id FK, kind text,  -- CHECK kind IN ('reference','script','asset')
                         path text, sha256 char(64), size_bytes bigint,
                         minio_key text, scan_status rag_scan_status,
                         created_at, updated_at,
                         UNIQUE (skill_id, path))
                         -- (skill_id, sha256) is a NON-unique index: content dedup is an
                         -- application-layer lookup, never a DB constraint (cf. §10.1)
agent_skills            (agent_id FK, skill_id FK,
                         bound_by FK, bound_at,
                         deleted_at null,            -- explicit unbind
                         cascade_deleted_at null,    -- unbound by the skill's own soft-delete
                         PRIMARY KEY (agent_id, skill_id))

-- Web search (per-project; BYO search key — §12.4)
search_keys              (id, project_id FK, provider enum('brave','serper','tavily','google_cse'),
                         ciphertext bytea, nonce bytea, dek_wrapped bytea,
                         ciphertext_hmac bytea, masked_preview text,
                         test_status enum('ok','failed','untested'),
                         test_error text null, last_test_at,
                         is_active bool,
                         config jsonb,  -- e.g. google_cse.cx, tavily.search_depth
                         created_at, deleted_at,
                         UNIQUE(project_id) WHERE is_active AND deleted_at IS NULL)

-- RAG
rag_configs             (id, project_id FK, name, chunk_strategy enum('fixed','semantic'),
                         chunk_params jsonb,
                         embed_key_id FK api_keys NULL,     -- which key pays for embeddings
                         embed_provider text, embed_model text,
                         rerank_enabled bool,
                         rerank_key_id FK api_keys NULL,    -- which key pays for rerank
                         rerank_provider text null, rerank_model text null,
                         top_k int,
                         created_at, deleted_at,
                         UNIQUE (project_id, name) WHERE deleted_at IS NULL)
rag_documents           (id, rag_config_id FK, filename, mime, size_bytes,
                         minio_path,
                         status enum('ingesting','ready','failed','quarantined'),
                         scan_status enum('pending','clean','quarantined','skipped') default 'pending',
                         scan_at timestamptz null,
                         uploaded_by FK users, uploaded_at)
rag_chunks              (id bigserial, document_id FK, chunk_idx int, text text,
                         qdrant_point_id uuid)

-- Graph RAG
graphrag_configs        (id, project_id FK, agent_id FK UNIQUE,
                         builder_key_group_id FK, trigger_config jsonb,
                         last_build_at,
                         last_build_state enum('idle','running','neo4j_committed',
                                               'qdrant_committed','failed_compensating','failed'),
                         last_build_error text null,
                         -- state machine for the 2-phase commit across Neo4j+Qdrant
                         -- (see §11.2a): idle → running → neo4j_committed →
                         -- qdrant_committed → idle. Failure in step 2 leaves the
                         -- row in failed_compensating; a reconciliation worker
                         -- either rewinds Neo4j or retries Qdrant.
                         created_at, deleted_at)

-- Workspaces and chat
workspaces              (id, project_id FK, name, created_at, deleted_at)
chatrooms               (id, workspace_id FK, name,
                         allow_org_members bool, allow_project_members bool,
                         allow_project_owners_only bool, allow_guest_links bool,
                         -- guest_token: 32 random bytes from a CSPRNG, base64url
                         -- encoded, giving ≈192 bits of entropy (collision prob
                         -- under the entire platform's lifetime is < 2^-128).
                         guest_token text UNIQUE,
                         version int not null default 1,
                         created_at, deleted_at)
chatroom_agents         (chatroom_id FK, agent_id FK, PRIMARY KEY(chatroom_id, agent_id))
chatroom_guests         (chatroom_id FK, user_id FK, joined_via_token text,
                         joined_at, PRIMARY KEY(chatroom_id, user_id))
messages                (id, chatroom_id FK, sender_type enum('user','agent','system'),
                         sender_id uuid, content_md text, content_tsv tsvector,
                         metadata jsonb,   -- {rag_chunks, graphrag_refs, mcp_calls,
                                           --  compact_summary, tool_calls, skill_reads}
                         version int not null default 1,  -- optimistic lock for PATCH /api/messages/{id}
                         created_at, edited_at, deleted_at)

-- Preserves the pre-edit state of a message per R13.21. Retained until the
-- parent message is hard-deleted.
message_edits           (id, message_id FK, old_content_md text,
                         edited_by_user_id FK users, edited_at)

message_attachments     (id, message_id FK, filename, mime, size_bytes,
                         minio_path,
                         status enum('active','quarantined','expired') default 'active',
                         scan_status enum('pending','clean','quarantined','skipped') default 'pending',
                         scan_at timestamptz null,
                         expires_at)

-- Workflows
workflows               (id, workspace_id FK, name, definition jsonb,
                         version int not null default 1,   -- optimistic lock, §E9
                         created_at, deleted_at,
                         UNIQUE (workspace_id, name) WHERE deleted_at IS NULL)
workflow_runs           (id, workflow_id FK, trigger_type text, started_by_user_id FK,
                         state enum('running','waiting','succeeded','failed','cancelled'),
                         started_at, ended_at)
-- Retention: workflow_runs (+ their workflow_steps) older than 90 days are
-- either deleted or moved to workflow_runs_archive by a nightly job. The
-- archive is plain jsonb-summarized rows; no steps are preserved. Admin
-- can adjust the cutoff in rate_limit_policies-style runtime config.
workflow_steps          (id, run_id FK, node_id text,
                         state enum('pending','running','succeeded','failed','skipped','cancelled'),
                         started_at, ended_at,
                         input jsonb, output jsonb, error text null)

-- Approvals and A2A
approvals               (id, workflow_run_id FK, mode, leader_agent_id, timeout_seconds,
                         state enum('pending','approved','rejected','timeout_leader'),
                         started_at, ended_at)
approval_votes          (approval_id FK, voter_agent_id FK, vote bool, rationale text,
                         cast_at, PRIMARY KEY(approval_id, voter_agent_id))
instructions            (id, chain_id uuid, path uuid[], depth int,
                         issuer_agent_id FK, target_agent_id FK, payload jsonb,
                         state enum('issued','delivered','completed','rejected_loop',
                                    'timeout'),
                         issued_at, resolved_at)
agent_instances         (id, agent_id FK, parent_id uuid null, chatroom_id FK,
                         run_context jsonb, spawned_at, destroyed_at)

-- Notifications and audit
notifications           (id, user_id FK, kind text, payload jsonb, read_at, created_at)
audit_logs              (id bigserial, actor_user_id FK null, actor_ip inet,
                         action text, resource_type text, resource_id uuid null,
                         metadata jsonb, session_id uuid null, request_id uuid null,
                         created_at)

-- Platform administrators (§16, §22.13). Append-only bootstrap + runtime
-- add/remove via /api/admin/admins. The last row cannot be deleted (enforced
-- at application layer + a trigger that counts active rows).
admins                  (user_id FK users PRIMARY KEY,
                         promoted_by_user_id FK users null,
                         promoted_at timestamptz,
                         revoked_at timestamptz null)

-- Record of "view-as" sessions (R16.04). Paired with audit events
-- admin.view_as_started / admin.view_as_ended. Used to enforce per-session
-- read-only mode and to stamp every derived action with impersonation context.
admin_impersonation_sessions (id, admin_user_id FK users,
                         target_user_id FK users,
                         started_at, ended_at timestamptz null,
                         started_request_id uuid)

-- Original-Creator transfer requests (§8.5). At most one row per Org with
-- resolved_at IS NULL, enforced by a partial unique index.
original_creator_transfers (id, org_id FK orgs,
                         initiator_user_id FK users,
                         target_user_id   FK users,
                         state enum('pending','accepted','rejected','cancelled','expired','admin_forced'),
                         created_at, resolved_at timestamptz null, expires_at timestamptz,
                         UNIQUE (org_id) WHERE resolved_at IS NULL)

-- Unified invitation record for both Org and Project invites (§22.2a).
-- scope_type distinguishes Org vs Project; scope_id points to the owning row.
-- invitee_user_id is null until the invitee registers+verifies (the email is
-- the stable identity during that window).
invites                 (id, scope_type enum('org','project'),
                         scope_id uuid,
                         role enum('owner','member'),
                         inviter_user_id FK users,
                         invitee_email citext,
                         invitee_user_id FK users null,
                         state enum('pending','accepted','rejected','revoked','expired'),
                         token_hash text,   -- SHA-256 of the one-use link token
                         expires_at,
                         created_at, resolved_at timestamptz null,
                         UNIQUE (scope_type, scope_id, invitee_email) WHERE state = 'pending')

-- Per-project allowlist of outbound hostnames that the MCP Egress Proxy
-- will forward to (R12.04). Empty by default; Project Owners add entries.
mcp_egress_allowlist    (id, project_id FK, hostname text,
                         added_by_user_id FK users, added_at, note text null,
                         UNIQUE (project_id, hostname))

-- Workflow run archive (compacted history beyond the 90-day retention window).
-- No workflow_steps preserved; only a jsonb summary for audit-level inspection.
workflow_runs_archive   (id, workflow_id FK workflows, trigger_type text,
                         started_by_user_id FK users null,
                         state text,
                         started_at, ended_at,
                         summary jsonb,   -- {node_count, failures, total_tokens, ...}
                         archived_at)

rate_limit_policies     (key text primary key, window_sec int, max_count int,
                         scope enum('user','ip','user_and_ip'))
```

Indexes of note:

| Table | Index | Purpose |
|---|---|---|
| `users` | `UNIQUE (email) WHERE deleted_at IS NULL` | live-account uniqueness |
| `orgs`  | `UNIQUE (name) WHERE deleted_at IS NULL` | live-org uniqueness |
| `org_members` | `EXCLUDE (org_id WITH =) WHERE is_original_creator` | at most one Original Creator per Org |
| `projects` | `UNIQUE (owner_user_id, name) WHERE deleted_at IS NULL` + same for `owner_org_id` | live-project uniqueness per owner |
| `project_members` | `(project_id, user_id)` primary-unique + `(user_id)` for "my projects" | membership lookup |
| `api_keys` | `(owner_user_id, provider)` + `(provider)` | per-user listing, test-call fanout |
| `key_group_members` | `UNIQUE (group_id, priority)` | no duplicate priorities |
| `key_usage_events` | `(key_id, at DESC)` + `(agent_id, at DESC)` + monthly partitioning on `at` | usage dashboards + hourly limiter lookup |
| `agents` | `UNIQUE (project_id, name) WHERE deleted_at IS NULL` + `(key_group_id)` | lookup |
| `messages` | `(chatroom_id, created_at DESC) WHERE deleted_at IS NULL` | scroll-back |
| `messages` | `GIN (content_tsv)` | FTS search (R13.18) |
| `message_attachments` | `(expires_at)` for the nightly expiry sweep | TTL enforcement |
| `workflows` | `UNIQUE (workspace_id, name) WHERE deleted_at IS NULL` | lookup |
| `workflow_runs` | `(workflow_id, started_at DESC)`, `(state, started_at)` | list + retention job |
| `workflow_steps` | `(run_id, started_at)` | step trace |
| `instructions` | `(chain_id)` + `(issuer_agent_id, issued_at DESC)` | loop detection + audit |
| `audit_logs` | `(actor_user_id, created_at DESC)`, `(resource_type, resource_id)`, `(created_at)` (retention job) | queries + retention |
| `notifications` | `(user_id, read_at NULLS FIRST, created_at DESC)` | unread-first dashboards |
| `invites` | `UNIQUE (scope_type, scope_id, invitee_email) WHERE state='pending'`, `(invitee_email, state)`, `(token_hash)` | dedup + invite page lookup |
| `original_creator_transfers` | `UNIQUE (org_id) WHERE resolved_at IS NULL`, `(target_user_id, state)` | single pending + inbound list |
| `mcp_egress_allowlist` | `UNIQUE (project_id, hostname)` | dedup |
| `search_keys` | `UNIQUE (project_id) WHERE is_active AND deleted_at IS NULL` | single active per project |
| `sessions` | `(user_id)`, `(last_used_at)` for idle-session cleanup | auth |
| `admins` | `(revoked_at)` partial for `WHERE revoked_at IS NULL` | last-admin safeguard |

### 21.2 Redis layout

| Key pattern | Purpose | TTL |
|---|---|---|
| `session:{refresh_token_hash}` | Active refresh tokens | 30 d rotating |
| `ratelimit:{scope}:{key}:{window}` | Sliding-window counters | window size |
| `keyuse:{key_id}:{minute_bucket}` | Per-minute token/request counters | 61 min |
| `a2a:agent:{agent_id}` | Stream of A2A messages | – (consumed) |
| `ws:presence:{room_id}` | Set of connected user_ids | – |
| `ws:user:{user_id}` | Set of WS connection ids | – |
| `notify:stream:{user_id}` | Push stream for new notifications | – |
| `idempotency:{req_id}` | Dedup of idempotent POSTs | 1 h |

### 21.3 Neo4j

One subgraph per Concept Map or Knowledge Map config, scoped by the `graphrag_config_id`
property on every node and relation.

```
(:Entity {graphrag_config_id, project_id, name, type, build_id})
-[:REL {graphrag_config_id, relation, confidence, evidence_refs, source_member_ids,
        first_seen_at, last_seen_at, build_id}]->
(:Entity ...)
```

`evidence_refs` holds message ids for a Concept Map and `{document_id}#{chunk_idx}`
tokens for a Knowledge Map.

### 21.4 Qdrant

Two collections per project:
- `rag_{project_id}` — RAG document chunks.
- `graphrag_{project_id}` — Graph RAG entity descriptions.

Both with payload filters: `doc_id`, `chunk_idx`, `agent_ids`, `kind`, `project_id`.

### 21.5 MinIO buckets

- `chat-uploads` (lifecycle: 3-day expiration).
- `rag-sources` (kept as long as the RAG document row exists).
- `exports` (lifecycle: 24-hour expiration).
- `prompt-assistant-files` (no TTL; kept as long as the assistant reference-file row exists, §29).
- `skill-bundles` (no TTL; kept as long as the skill file row exists, §31). Generated `.zip` exports are transient and use the existing `exports` bucket.

---

## 22. REST API Surface

This section enumerates endpoints. Unless noted, all require a valid JWT and respect §5.2 authorization. Responses are JSON. Errors use RFC 7807 `application/problem+json`. Idempotency is available on POST create endpoints via `Idempotency-Key` header.

### 22.1 Authentication

| Method | Path | Description |
|---|---|---|
| POST | `/api/auth/register` | Create user `{email, password}`. Emails verification link. |
| POST | `/api/auth/verify-email` | Body `{token}`. Transitions user to `active`. |
| POST | `/api/auth/login` | `{email, password}` → `{access_token, refresh_token}`. |
| POST | `/api/auth/refresh` | `{refresh_token}` → rotates, returns new pair. |
| POST | `/api/auth/logout` | Invalidates current refresh token. |
| POST | `/api/auth/request-password-reset` | `{email}` → emails token. |
| POST | `/api/auth/reset-password` | `{token, new_password}`. |
| POST | `/api/auth/change-password` | `{current, new}`. |
| POST | `/api/auth/change-email` | `{new_email, password}`; sends re-verification. |
| GET | `/api/auth/me` | Current user profile. |
| GET | `/api/auth/sessions` | List active refresh tokens. |
| DELETE | `/api/auth/sessions/{id}` | Revoke one. |

### 22.2 Organizations

| Method | Path | Description |
|---|---|---|
| GET | `/api/orgs` | List Orgs the caller belongs to. |
| POST | `/api/orgs` | Create Org; caller becomes Original Creator + Owner; default project auto-created. |
| GET | `/api/orgs/{id}` | Read. |
| PATCH | `/api/orgs/{id}` | Rename. Requires `If-Match: <version>`. |
| DELETE | `/api/orgs/{id}` | Soft-delete (Original Creator or Admin). |
| POST | `/api/orgs/{id}/restore` | Admin only. |
| GET | `/api/orgs/{id}/members` | List members. |
| POST | `/api/orgs/{id}/invites` | `{email}` — emails invitation. |
| DELETE | `/api/orgs/{id}/members/{uid}` | Remove member (Owner). |
| PATCH | `/api/orgs/{id}/members/{uid}` | Change role (except Original Creator). |
| POST | `/api/orgs/{id}/original-creator-transfers` | §8.5 — initiate transfer `{target_user_id}`. |
| POST | `/api/orgs/{id}/original-creator-transfers/{tid}/accept` | Target accepts. |
| DELETE | `/api/orgs/{id}/original-creator-transfers/{tid}` | Initiator cancels, or Admin cancels. |
| GET | `/api/orgs/{id}/original-creator-transfers` | List pending (max one). |

### 22.2a Invitations (inbound view)

| Method | Path | Description |
|---|---|---|
| GET | `/api/invites?state=pending\|accepted\|rejected` | List invites addressed to the caller (both Org and Project). |
| POST | `/api/invites/{id}/accept` | Accept. |
| POST | `/api/invites/{id}/reject` | Reject. |

### 22.3 Projects

| Method | Path | Description |
|---|---|---|
| GET | `/api/projects?scope=user|org&id=…` | List projects in scope. |
| POST | `/api/projects` | `{owner_type, owner_id, name}`. |
| GET | `/api/projects/{id}` | Read. |
| PATCH | `/api/projects/{id}` | Rename. |
| DELETE | `/api/projects/{id}` | Soft-delete. |
| POST | `/api/projects/{id}/restore` | Admin only. |
| GET | `/api/projects/{id}/members` | List. |
| POST | `/api/projects/{id}/invites` | `{email}`. |
| DELETE | `/api/projects/{id}/members/{uid}` | Remove. |
| PATCH | `/api/projects/{id}/members/{uid}` | Change role. |

### 22.4 Keys

| Method | Path | Description |
|---|---|---|
| GET | `/api/keys` | List caller's keys (no secrets). |
| POST | `/api/keys` | `{provider, name, secret}`; runs test call. |
| POST | `/api/keys/{id}/retest` | Re-runs test call. |
| DELETE | `/api/keys/{id}` | Delete. |
| GET | `/api/projects/{pid}/keys` | List keys carried into project. |
| POST | `/api/projects/{pid}/keys` | Carry a key into project `{key_id}`. |
| DELETE | `/api/projects/{pid}/keys/{key_id}` | Withdraw. |
| GET | `/api/projects/{pid}/keys/{key_id}/usage?window=1h|24h|7d|30d` | Usage. |

### 22.5 Key Groups

| Method | Path | Description |
|---|---|---|
| GET | `/api/projects/{pid}/key-groups` | List. |
| GET | `/api/key-groups/{id}` | Read a group including member keys (masked), priority order, per-key limits, and rotation settings. |
| POST | `/api/projects/{pid}/key-groups` | Create. |
| PATCH | `/api/key-groups/{id}` | Edit rotation/limit settings at the group level. |
| DELETE | `/api/key-groups/{id}` | Delete. |
| POST | `/api/key-groups/{id}/keys` | `{key_id, priority, limits, rotation}`. |
| PATCH | `/api/key-groups/{id}/keys/{key_id}` | Change priority/limits. |
| DELETE | `/api/key-groups/{id}/keys/{key_id}` | Remove from group. |
| POST | `/api/key-groups/{id}/reorder` | `{priorities:{key_id:int}}` — bulk re-number priorities atomically. |

### 22.6 Agents

| Method | Path | Description |
|---|---|---|
| GET | `/api/projects/{pid}/agents` | List (matrix row 28). |
| GET | `/api/projects/{pid}/agents/names` | Names only, `{id, name}`; any project role and the [R5.07] room path. |
| POST | `/api/projects/{pid}/agents` | Create. |
| GET | `/api/agents/{id}` | Read (matrix row 28). |
| PATCH | `/api/agents/{id}` | Edit. |
| DELETE | `/api/agents/{id}` | Soft-delete. |

### 22.7 RAG

| Method | Path | Description |
|---|---|---|
| GET | `/api/projects/{pid}/rag-configs` | List. |
| POST | `/api/projects/{pid}/rag-configs` | Create. |
| PATCH | `/api/rag-configs/{id}` | Edit. |
| DELETE | `/api/rag-configs/{id}` | Delete (cascades chunks). |
| POST | `/api/rag-configs/{id}/documents` (multipart) | Upload doc. |
| GET | `/api/rag-configs/{id}/documents` | List. |
| DELETE | `/api/rag-documents/{id}` | Delete one doc. |

### 22.8 Graph RAG

| Method | Path | Description |
|---|---|---|
| GET | `/api/projects/{pid}/graphrag-configs` | List configs in project. |
| POST | `/api/projects/{pid}/graphrag-configs` | Create config (`agent_id` in body). |
| PATCH | `/api/graphrag/{id}` | Edit trigger, key-group. |
| POST | `/api/graphrag/{id}/build` | Manually trigger build. |
| GET | `/api/graphrag/{id}/status` | Last build status, size. |
| DELETE | `/api/graphrag/{id}` | Delete (cascades neo4j subgraph). |

### 22.9 MCP

| Method | Path | Description |
|---|---|---|
| GET | `/api/agents/{id}/mcp` | List attached servers. |
| POST | `/api/agents/{id}/mcp` | Attach `{source, reference, allowed_tools}`. |
| DELETE | `/api/agents/{id}/mcp/{mcp_id}` | Detach. |
| POST | `/api/agents/{id}/mcp/{mcp_id}/test` | For `url`- and `package`-source MCP servers: performs a handshake (`initialize` + `tools/list` per MCP protocol) in a short-lived sandbox and returns `{ok, tool_names[], duration_ms, error?}`. No state is retained. |
| GET | `/api/projects/{pid}/mcp/egress-allowlist` | Read. |
| PUT | `/api/projects/{pid}/mcp/egress-allowlist` | Set. |

### 22.9a Web Search keys (BYO, §12.4)

| Method | Path | Description |
|---|---|---|
| GET    | `/api/projects/{pid}/search-keys` | List (masked; never returns secret). |
| POST   | `/api/projects/{pid}/search-keys` | Upload `{provider, secret, config}`; runs live test. |
| POST   | `/api/projects/{pid}/search-keys/{id}/retest` | Re-runs test call. |
| POST   | `/api/projects/{pid}/search-keys/{id}/activate` | Mark as the active provider (atomically deactivates others). |
| DELETE | `/api/projects/{pid}/search-keys/{id}` | Delete. |

### 22.10 Workspaces & Chat Rooms

| Method | Path | Description |
|---|---|---|
| GET | `/api/projects/{pid}/workspaces` | List. |
| POST | `/api/projects/{pid}/workspaces` | Create (one default chat room auto-created). |
| DELETE | `/api/workspaces/{id}` | Soft-delete. |
| GET | `/api/workspaces/{id}/chatrooms` | List. |
| POST | `/api/workspaces/{id}/chatrooms` | Create. |
| PATCH | `/api/chatrooms/{id}` | Change name, access flags. |
| DELETE | `/api/chatrooms/{id}` | Soft-delete. |
| GET | `/api/chatrooms/{id}/messages?before=<id>&limit=` | Pagination (scroll-back). |
| GET | `/api/chatrooms/{id}/messages?since=<id>` | Delta (WS reconnect). |
| GET | `/api/messages/{id}` | Read a single message (permalink / quote). Scope enforced. |
| POST | `/api/chatrooms/{id}/messages` | Send user message `{content_md, attachment_ids}`. |
| PATCH | `/api/messages/{id}` | Edit (per §13.8 rules). Requires `If-Match: <version>`. |
| DELETE | `/api/messages/{id}` | Delete (self or owner). |
| GET | `/api/chatrooms/{id}/search?q=` | FTS search. |
| POST | `/api/chatrooms/{id}/export` | Queue export; returns job id. |
| GET | `/api/exports/{job_id}` | Job status; when ready, a download link minted per request (valid 15 min). The archive is retained 24 h. |
| GET | `/api/files/{ticket}` | Streams a stored file for a short-lived signed ticket issued by another endpoint; 404 invalid, 410 expired. |
| POST | `/api/chatrooms/{id}/attachments` (multipart) | Upload attachment ≤ 32 MB (single-shot). For larger files use the tus endpoint (§22.15). |
| GET | `/api/attachments/{id}` | Read metadata + short-lived download link. |
| GET | `/api/chatrooms/{id}/agents` | List agents bound to this room. |
| POST | `/api/chatrooms/{id}/agents` | `{agent_id}` — bind. |
| DELETE | `/api/chatrooms/{id}/agents/{agent_id}` | Unbind. |
| GET | `/api/chatrooms/{id}/agents/{agent_id}/wakeup` | Room wake-up settings: effective values, field sources, binding id/version, next refresh ([R15.25], matrix row 29). |
| PATCH | `/api/chatrooms/{id}/agents/{agent_id}/wakeup` | Change room overrides; body carries `binding_id` and `expected_version`, stale version is 409. |
| POST | `/api/chatrooms/{id}/agents/{agent_id}/wakeup/reset` | Reset scope `runtime` or `room`; same version rule. |
| GET | `/api/chatrooms/{id}/guest-link` | Get permanent guest URL. |

### 22.11 Workflows

| Method | Path | Description |
|---|---|---|
| GET | `/api/workspaces/{id}/workflows` | List. |
| POST | `/api/workspaces/{id}/workflows/validate` | Body: `{definition}`. Runs JSON-Schema + all 14 semantic linter rules (docs/workflow.schema.md §5). Returns `{valid, errors:[], warnings:[]}` without persisting. |
| POST | `/api/workspaces/{id}/workflows` | Create with definition JSON. Runs the same validation server-side. |
| PATCH | `/api/workflows/{id}` | Edit. Requires `If-Match: <version>`. |
| DELETE | `/api/workflows/{id}` | Soft-delete. |
| POST | `/api/workflows/{id}/runs` | Trigger a run. |
| GET | `/api/workflows/{id}/runs` | List runs. |
| GET | `/api/workflow-runs/{id}` | Read with step trace. |
| POST | `/api/workflow-runs/{id}/cancel` | Cancel. |

### 22.12 Notifications

| Method | Path | Description |
|---|---|---|
| GET | `/api/notifications` | List (paginated). |
| POST | `/api/notifications/read` | `{ids:[…]}` → mark read. |

### 22.13 Admin

All under `/api/admin/*`. Role = Admin required.

| Method | Path | Description |
|---|---|---|
| GET | `/api/admin/users?q=&status=` | Search/list. |
| GET | `/api/admin/users/{id}` | Full detail including orgs, projects, keys (masked), recent activity. |
| POST | `/api/admin/users/{id}/ban` | `{reason}`. |
| POST | `/api/admin/users/{id}/unban` | Lift ban. |
| POST | `/api/admin/users/{id}/delete` | Soft-delete. |
| POST | `/api/admin/users/{id}/hard-delete` | After 60-day grace. Irreversible. |
| POST | `/api/admin/users/{id}/impersonate` | Starts read-only view-as session. |
| POST | `/api/admin/users/{id}/end-impersonate` | Ends view-as. |
| GET | `/api/admin/ip-bans` | List IP bans. |
| POST | `/api/admin/ip-bans` | Add `{cidr, reason}`. |
| DELETE | `/api/admin/ip-bans/{id}` | Remove. |
| GET | `/api/admin/admins` | List platform admins. |
| POST | `/api/admin/admins` | Promote `{user_id}` to Admin. Audit-logged; requires confirmation. |
| DELETE | `/api/admin/admins/{user_id}` | Demote. The last Admin cannot be demoted (404 + `{error:"last_admin"}`). |
| GET | `/api/admin/orgs` | List all Orgs. |
| POST | `/api/admin/orgs/{id}/force-delete` | Bypass Original-Creator requirement. |
| GET | `/api/admin/projects` | List all Projects. |
| GET | `/api/admin/audit?filters…` | Search audit logs. |
| POST | `/api/admin/restore/{type}/{id}` | Restore soft-deleted (user/org/project/agent/workflow/chatroom) within 60 d. |
| GET | `/api/admin/metrics` | System health + usage aggregate. |
| PATCH | `/api/admin/rate-limits/{key}` | Tune rate limits at runtime. |
| POST | `/api/admin/graphrag/{id}/reset` | Force `last_build_state = 'idle'` (§11a.02). |

### 22.14 WebSocket endpoints

| Path | Events pushed |
|---|---|
| `/ws/user/{user_id}` | notifications, ban-kick, `rag.document.status_changed`, `rag.document.failed` (scoped to caller's projects) |
| `/ws/chatroom/{id}` | see §13.7 [R13.19] |
| `/ws/workflow-runs/{id}` | step transitions, approval prompts |
| `/ws/rag-configs/{id}` | `document.ingesting / ready / failed`, per-document progress (percent) for configs the caller may read |
| `/ws/admin/tail` | Admin-only live audit tail |
| `/ws/prompt-assistant/{session_id}` | `assistant.token / finished / error` for the session owner (§29) |

All WS connections are authenticated via the access token passed in the `Sec-WebSocket-Protocol` subprotocol (format: `bearer.<access_token>`; clients send `Sec-WebSocket-Protocol: bearer.<token>` and the server echoes the protocol in the handshake response). Reauth upon token expiry via a `refresh` message on the same socket (JSON `{"type":"refresh","access_token":"..."}`).

### 22.15 Resumable large-file upload (tus, §D10)

All file uploads larger than the 32 MB single-shot cap (R22.10 attachments, R10.02 RAG ingest) MUST go through the **tus v1.0.0** resumable-upload protocol mounted at `/api/tus`. tus is an IETF-track open standard implemented by a vetted Python library (`tuspy-server` or similar in a pinned version).

- **[R22.15.01]** Endpoint: `/api/tus` (POST for creation; HEAD/PATCH for resume).
- **[R22.15.02]** Required headers per tus spec: `Tus-Resumable: 1.0.0`, `Upload-Length`, `Upload-Offset`, `Upload-Metadata`.
- **[R22.15.03]** `Upload-Metadata` MUST include:
  - `purpose` one of `chat_attachment`, `rag_source`, `skill_bundle`.
  - `project_id` (UUID of target project).
  - `chatroom_id` (UUID) when `purpose = chat_attachment`.
  - `rag_config_id` (UUID) when `purpose = rag_source`.
  - `filename`, `mime`.
- **[R22.15.04]** Server-side enforcement:
  - Authentication: Bearer JWT in `Authorization` header on the Creation POST.
  - Authorization: caller must have upload permission for the declared project/chatroom/rag-config.
  - Max total size: 1 GB. Larger Creation requests return `413`.
  - Chunk size cap: 16 MB per PATCH.
  - Expiration: an incomplete upload is abandoned after 24 h; the temporary storage is deleted.
- **[R22.15.05]** On completion the server returns:
  - `Location: /api/tus/{upload_id}` (the tus resource URL).
  - A custom header `X-SMAP-Resource: /api/{chat|rag}/.../{new_id}` pointing to the materialized resource (attachment or rag document) the client can then reference in subsequent calls.
- **[R22.15.06]** The Creation POST itself is rate-limited (§19) at 20 / min / user, separate from the per-chunk PATCH calls which are 300 / min / user.
- **[R22.15.07]** Virus scanning hook: after completion, the backend dispatches a `file.scan_requested` worker task. Operators may configure ClamAV or equivalent; if not configured, a no-op passes the file. Files that fail the scan are quarantined, the parent resource is flagged `status = 'quarantined'`, and an audit event `attachment.quarantined` / `rag.document.quarantined` is written.

### 22.16 Prompt Assistant & Prompt Templates (§29)

| Method & Path | Purpose |
|---|---|
| `GET/PUT /api/me/prompt-assistant/config`, `POST/DELETE .../files` | Personal assistant config + reference files |
| `GET/POST/PATCH/DELETE /api/me/prompt-templates[/{id}]` | Personal templates |
| `GET/PUT /api/orgs/{org_id}/prompt-assistant/config`, `POST/DELETE .../files` | Org assistant config (Org Owner) |
| `GET/POST/PATCH/DELETE /api/orgs/{org_id}/prompt-templates[/{id}]` | Org templates (Org Owner) |
| `GET/PUT /api/admin/prompt-assistant/config`, `POST/DELETE .../files` | Platform assistant config (Admin) |
| `GET/POST/PATCH/DELETE /api/admin/prompt-templates[/{id}]` | Platform templates (Admin) |
| `GET /api/projects/{project_id}/prompt-assistant` | Resolved effective config (metadata only; never the key) |
| `GET /api/projects/{project_id}/prompt-templates` | Merged template list for the project |
| `POST /api/projects/{project_id}/prompt-assistant/sessions` | Create ephemeral session → `session_id` |
| `POST /api/prompt-assistant/sessions/{session_id}/messages` | Send message → 202; reply streams over WS |

### 22.17 Skills (§31)

| Method & Path | Purpose |
|---|---|
| `GET/POST/PATCH/DELETE /api/agents/{agent_id}/skills[/{id}]` | Agent-private skills |
| `GET/POST/PATCH/DELETE /api/projects/{project_id}/skills[/{id}]` | Project skills |
| `GET/POST/PATCH/DELETE /api/orgs/{org_id}/skills[/{id}]` | Org skills (Org Owner) |
| `GET/POST/PATCH/DELETE /api/admin/skills[/{id}]` | Platform skills (Admin) |
| `GET/POST/PATCH/DELETE /api/skills/{skill_id}/files[/{file_id}]` | Bundled files; upload or author, both editable |
| `GET/POST/DELETE /api/agents/{agent_id}/skill-bindings[/{skill_id}]` | Bind / unbind; containment proven per [R31.08] |
| `POST /api/skills/{skill_id}/copy` | Fork into another scope, fully detached ([R31.06]) |
| `POST /api/skills/{skill_id}/restore` | Restore within the 60-day window ([R31.05]) |
| `POST /api/skills/imports` | Import a `.zip` bundle → 202 + task id |
| `GET /api/skills/imports/{task_id}` | Import status ([R31.28]) |
| `POST /api/skills/{skill_id}/export` | Deterministic bundle → 202; `.zip` via a download link ([R31.21]) |

---

## 23. Bounded Contexts (DDD layout)

Each bounded context is a Python package with the same internal structure:

```
backend/
  app/
    api/            # FastAPI routers (thin)
    config/
    main.py
  contexts/
    identity/
      domain/       # entities, value objects, domain events
      application/  # use-cases, services, DTOs
      infrastructure/ # SQLAlchemy repos, vault client, etc.
      interfaces/   # REST routers, WS handlers
    tenancy/         …same layout…
    keys/
    agents/
    agent_groups/    # agent groups + membership
    knowledge/       # RAG + GraphRAG
    conversation/    # workspaces, chat rooms, messages
    activities/      # structured activities (§30)
    orchestration/   # A2A envelope, wake-up config, instruct/sub-agent
    prompt_studio/   # prompt assistant configs + prompt templates (§29)
    workflow/
    audit/
    notification/
    skills/          # SKILL.md bodies, bundled files, agent bindings
  shared_kernel/
    auth/           # JWT, password hashing, decorators
    db/             # base classes, unit-of-work
    events/         # event-bus abstractions
    errors/
    i18n/
tests/
  unit/
  integration/
  e2e/
```

- **[R23.01]** No cross-context SQL joins. Cross-context reads go through the target context's application service.
- **[R23.02]** Domain events are published via the shared event bus; handlers live inside the consuming context.
- **[R23.03]** Every context exposes an `application` facade; `api/` routers call only these facades, never repositories directly.

---

## 24. Frontend Architecture

The frontend is an opinionated, strictly layered Vue 3 + TypeScript SPA. **Separation of Concerns is a first-class acceptance criterion**, enforced by folder structure, dependency-direction lint rules, and CI.

### 24.1 Layering model

Five layers, strictly stacked. Higher layers may depend on lower; never the reverse.

```
┌──────────────────────────────────────────────────────────────┐
│ L5  Views          routed pages, one file per route          │
├──────────────────────────────────────────────────────────────┤
│ L4  Composables    reactive business logic (useXxx functions)│
├──────────────────────────────────────────────────────────────┤
│ L3  Stores         Pinia (UI / session state) +              │
│                    TanStack Query cache (server state)       │
├──────────────────────────────────────────────────────────────┤
│ L2  API / WS       typed endpoint functions + ws channels    │
├──────────────────────────────────────────────────────────────┤
│ L1  Types / Schemas pure TS types + Zod runtime validators   │
└──────────────────────────────────────────────────────────────┘
                     ▲                                   ▲
                     │                                   │
          ┌──────────┴───────────┐          ┌────────────┴───────────┐
          │ Presentational       │          │ Transport              │
          │ components (L0)      │          │ (axios instance,       │
          │ props-in/events-out  │          │  ws client, interceptors)│
          └──────────────────────┘          └────────────────────────┘
```

- **[R24.01]** **L0 presentational components** (aka "dumb components") take props, emit events, have zero imports from L3/L4. They are portable to Storybook without mocks.
- **[R24.02]** **L2 API/WS** is the ONLY layer that may import `axios`, `fetch`, or the native `WebSocket` constructor. Components, stores, and composables never touch transport directly.
- **[R24.03]** **Transport** (the axios instance and WS client singletons) lives in `shared/transport/` and is imported only by L2.
- **[R24.04]** Views are thin: parse route params, call composables, pass props to components. No inline business logic.

### 24.2 Feature-slice layout (mirrors backend bounded contexts)

```
frontend/src/
├── app/                     # Root: bootstrap, router, global providers
│   ├── main.ts
│   ├── router.ts            # composes per-slice routes (24.6)
│   ├── plugins/             # i18n, pinia, query-client, error-handler
│   └── layouts/             # AppShell, AuthShell, AdminShell
│
├── slices/
│   ├── identity/            # auth, profile, sessions
│   ├── tenancy/             # orgs, projects, members, invites, OC transfers
│   ├── keys/                # api_keys, key_groups, search_keys
│   ├── prompt-studio/       # prompt assistant configs, prompt templates
│   ├── agents/              # agents, RAG, GraphRAG, MCP bindings
│   ├── agent-groups/        # agent-group CRUD, membership, group-owned Concept Map panel
│   ├── activities/          # chatroom-hosted activity plugins (one-way: never imports conversation)
│   ├── conversation/        # workspaces, chatrooms, messages, attachments
│   ├── workflow/            # workflow editor + runs viewer
│   ├── admin/               # admin console
│   ├── notifications/       # notification bell + list
│   └── skills/              # skill authoring, bundles, agent bindings
│
└── shared/
    ├── types/               # cross-slice domain types
    ├── transport/           # axios instance, WsManager, interceptors
    ├── api-client/          # OpenAPI-generated client (low level)
    ├── ui/                  # design-system components (Button, Modal, Drawer)
    ├── styles/              # tokens.css, reset.css, theme.css
    ├── i18n/                # loader, Intl helpers, pluralization
    ├── errors/              # typed error classes
    ├── composables/         # cross-slice (useBreakpoint, useClipboard)
    └── directives/          # v-focus, v-resize-observer
```

Every **slice** has the same internal shape:

```
slices/<name>/
├── api/          # L2: slice-specific endpoint wrappers + WS channel handlers
├── types/        # L1: TS types + Zod schemas for this slice
├── stores/       # L3: Pinia store(s) for slice-local UI state
├── queries/      # L3: TanStack Query keys + fetchers + mutations
├── composables/  # L4: useXxx functions built on queries + stores
├── components/   # L0: presentational, export as named
├── views/        # L5: routed pages; one per route
├── routes.ts     # route table contributed to the root router
├── locales/      # en.json (+ later jp.json, zh-TW.json, …)
├── __tests__/    # co-located tests
└── index.ts      # PUBLIC BARREL — the only entry for cross-slice imports
```

- **[R24.05]** **Barrel rule.** A slice's `index.ts` exports only what other slices may consume: route table, public composables, public types. Everything else (components, stores, queries, internal types) is internal. ESLint's `no-restricted-imports` enforces this.
- **[R24.06]** **Cross-slice dependency direction.** Allowed: `conversation → agent-groups → agents → keys → tenancy → identity → shared`. `conversation` is the top-level host: it additionally imports `workflow` (the chatroom hosts approval cards and the DLQ viewer and calls the approval/wakeup api) and `activities` (chatroom-hosted plugins); both sit below `conversation` and must never import it back — `workflow` imports `agent-groups`/`agents`/`keys`/`tenancy`/`identity` and wraps the read-only workspace/chatroom lookups it needs in its own `api/`; `activities` imports `agents`/`tenancy`. The `admin`, `notifications`, and `prompt-studio` slices import only rightward. Disallowed: any reverse direction. The `skills` slice (§31) imports only `keys` and `shared`; it is imported by `agents` and `admin`. The `agent-groups` slice is a first-class, project-scoped slice owning agent-group CRUD, membership, and the group-owned Concept Map panel; it may import `agents`/`keys`/`tenancy`/`identity`/`shared` and is imported by `conversation`. Codified in the `SLICE_DEPS` map in `eslint.config.js` with the `boundaries` plugin (which requires the TS-alias import resolver to see `@slices/*` imports); violations fail CI.
- **[R24.07]** `shared/` has **no** imports from any slice. One-way dependency by construction.

### 24.3 State management

Two complementary stores, each for distinct data classes:

| Concern | Tool | Examples |
|---|---|---|
| **Server state** (data owned by backend; cachable; invalidatable) | **TanStack Query for Vue** (`@tanstack/vue-query`) | Agent list, chat history, key usage |
| **Client state** (UI, session, transient) | **Pinia** | Sidebar collapsed?, selected tab, draft message, JWT access token |

- **[R24.08]** TanStack Query owns every remote resource's cache. Query keys follow the pattern `[slice, resource, ...params]`, e.g. `['agents','list', projectId]`.
- **[R24.09]** Mutations use `useMutation`; on success they `queryClient.invalidateQueries` the relevant keys. WS events call the same `invalidateQueries` (or apply optimistic patches via `setQueryData`) — see §24.7.
- **[R24.10]** Pinia stores NEVER cache server data. They hold session tokens, CSRF nonce (future), UI preferences, the view-as impersonation flag, and in-progress multi-step form drafts.
- **[R24.11]** The JWT access token lives in a Pinia store kept **only in memory**. On page reload, the refresh token (kept as an `httpOnly`-like path via a secure refresh endpoint protected by SameSite=strict if cookies are ever added; in v1 refresh token lives in memory + a single `sessionStorage` key cleared on logout) is exchanged for a new access token.

### 24.4 API / WS transport layer

```
shared/transport/
├── axios.ts         # configured instance + interceptors
├── ws-manager.ts    # single connection pool, reconnect, auth refresh
├── problem-json.ts  # RFC 7807 parser → typed errors
└── idempotency.ts   # UUID v4 header for POST creates
```

- **[R24.12]** **Axios interceptors** (in order):
  1. Inject `Authorization: Bearer <access_token>` from identity store.
  2. Inject `Idempotency-Key` on POST when caller opts in.
  3. Inject `Accept-Language` from i18n locale.
  4. On 401 with `type=auth/token-expired`: pause the request, silently refresh, replay once. If refresh fails, flush queue with `AuthError` and navigate to login.
  5. On 429: parse `Retry-After`, surface as `RateLimitError` with the value.
  6. Any non-2xx with `application/problem+json`: parse to a typed subclass of `ApiError` (see §24.11).
- **[R24.13]** The OpenAPI-generated client (`shared/api-client/`) is the low-level layer: one function per endpoint, fully typed from the backend schema. **Slice `api/` folders wrap these** into use-case-shaped calls (e.g., `fetchAgentList(projectId)`) that add domain semantics.
- **[R24.14]** **WsManager** is a singleton. Slice composables acquire channels through `wsManager.channel('/ws/chatroom/abc')` which returns a typed `Channel` object exposing `subscribe(eventName, handler)` and `send(payload)`. Reconnect, backoff, auth refresh, and message buffering during reconnect are centralized. Components never import `WebSocket`.

### 24.5 Component taxonomy

Three tiers, clearly named:

| Tier | Folder | Rules |
|---|---|---|
| **Atoms / design-system** | `shared/ui/` | Zero domain knowledge. Only props/events. `<BaseButton>`, `<BaseInput>`, `<BaseModal>`. |
| **Presentational (slice-local)** | `slices/<n>/components/` | Slice types in props allowed; no stores, no router, no API calls. Tested in isolation. |
| **Container** | `slices/<n>/views/` (and occasionally `components/*Container.vue`) | May import composables, router, stores. Keep template thin. |

- **[R24.15]** A presentational component with a `*Container.vue` sibling is preferred over a single smart component, wherever the view is used more than once.
- **[R24.16]** Naming convention: `BaseFoo.vue` (atom), `Foo.vue` (presentational), `FooView.vue` or `FooContainer.vue` (container). Storybook stories live next to presentational components in `Foo.stories.ts`.

### 24.6 Routing, guards, and authorization

- **[R24.17]** Each slice exports `routes.ts` with an array of `RouteRecordRaw`. `app/router.ts` composes them and adds a single not-found catch-all.
- **[R24.18]** Route `meta` declares auth requirements:
  ```ts
  meta: { requiresAuth: true, requiresVerifiedEmail: true, requiredRoles: ['ProjectOwner'] }
  ```
- **[R24.19]** Guards are **pure functions** tested independently, composed in `app/plugins/guards.ts`:
  1. `authGuard` — redirects unauthenticated users to `/login?next=`.
  2. `verifiedEmailGuard` — blocks unverified accounts from protected routes.
  3. `roleGuard` — reads `requiredRoles` and the resource-scoped role from the caller's cached membership; denies with a typed error (no 404 spoof).
  4. `banKickGuard` — listens for `ban-kick` WS events and immediately redirects.
- **[R24.20]** Authorization on the frontend is **advisory** (per backend R5.05): every render-time permission check is paired with a server-side check. The frontend uses a `<PermissionGate :cap="'create_agent'" :scope="projectId">` component that short-circuits to a disabled or hidden state when the cached role cannot satisfy.

### 24.7 Real-time integration

- **[R24.21]** A slice subscribing to a WS channel exposes a composable, e.g. `useChatroomSocket(chatroomId)`, returning reactive refs updated from server events. Internally, the composable:
  1. Acquires the channel from `WsManager`.
  2. Maps each event type to `queryClient.setQueryData` (patch) or `invalidateQueries` (refetch).
  3. Emits presence events into a slice Pinia store.
  4. Cleans up on `onScopeDispose`.
- **[R24.22]** **No component subscribes to WS directly.** Components read from query cache / Pinia; the composable is the sole WS-aware layer in each slice.
- **[R24.23]** On reconnect, composables replay a delta fetch (e.g. `GET /api/chatrooms/{id}/messages?since=`) before resuming event application, to avoid gaps.

### 24.8 Forms and validation

- **[R24.24]** Every form uses **vee-validate** with **Zod** as the schema resolver. Schemas live in `slices/<n>/types/` and are reused for API request validation (client-side pre-flight).
- **[R24.25]** Backend RFC 7807 errors with a top-level extension member `field_errors: [{location, path, message}]` are piped to vee-validate's `setErrors()` so server-side validation appears as inline or form-level errors without ad-hoc plumbing. `location` names the request part the failure came from (`body`, `query`, `path`, `header`, `cookie`) and `path` is relative to it; only `body` entries are attached to form fields, since a path or query failure can share a name with an input the user cannot correct.
- **[R24.26]** A `<FormField>` wrapper component handles label, error message, help text, and ARIA wiring — components never hand-roll this markup.

### 24.9 Styling and design tokens

- **[R24.27]** *(amended 2026-07-05)* Base library: the in-house `S*` component library under `frontend/src/shared/ui/` (43 components). No external UI kit; Element Plus was dropped before v1 implementation.
- **[R24.28]** *(amended 2026-08-22)* Design tokens live in `frontend/src/shared/styles/main.css` in the Tailwind v4 `@theme` block as CSS custom properties, themed light/dark via the `data-theme` attribute on `<html>`. The token vocabulary covers colour (surface roles canvas / raised / recessed, semantic, status tint/on, the foreground of a filled accent or danger surface, and three rule weights: control boundary, container boundary, and interior separator), spacing, typography (size, weight, line-height and tracking), control height, radius, shadow/elevation, motion (duration/easing/distance), layout, and z-index scales. Components consume tokens and declare no literal type, spacing, elevation or neutral colour value. Every foreground-on-background pair in the vocabulary meets WCAG 2.1 AA in both themes, and the control-boundary weight meets 1.4.11's 3:1; this is enforced by a test that parses the theme blocks, not by review.
- **[R24.29]** *(amended 2026-07-05)* Tailwind CSS v4 is the utility layer (via `@tailwindcss/vite`); component styling uses scoped `<style>` blocks consuming the `@theme` tokens.
- **[R24.30]** *(amended 2026-07-05)* Scoped styles only. Global CSS is restricted to `shared/styles/` (tokens, base, a11y utilities `.sr-only`/`.skip-link`, third-party overrides). Enforced by lint gate 6.
- **[R24.49]** *(amended 2026-08-21)* Motion language: interface motion follows a documented restrained-professional spec - route transitions 150-200 ms fade plus a rise of at most 6 px, hover elevation lift of 1 to 2 px, a pressed state of a 1 px depression and one elevation step down, first-load-only list stagger of at most 300 ms total, easings and durations from the motion tokens. All motion collapses under `prefers-reduced-motion: reduce`, under which a pressed state changes instantly rather than disappearing.
- **[R24.50]** *(added 2026-08-21)* The interface typeface is a self-hosted variable Latin webfont served from the application's own origin, subset to Latin and Latin-Extended by `unicode-range`, loaded with `font-display: swap` and preloaded from the document head. CJK families are named explicitly in the font stack after it and are never resolved through it. No external font host is referenced: the deployed CSP is `font-src 'self' data:` and is not relaxed to admit one.

### 24.10 Responsive and mobile

- **[R24.31]** Breakpoints: 480, 768, 1024, 1280 px. Exposed as CSS variables and a `useBreakpoint()` composable so layout-sensitive components can react in JS too.
- **[R24.32]** Chat uses four responsive layout bands. Below 768 px the feed is single-pane and the agent and people/observer side panels open as drawers. From 768 through 1023 px the target layout is likewise single-pane with both side panels available as drawers; until the announced change that moves it there, this band keeps a persistent agent rail beside the feed with people/observer as a drawer, which is a recorded and pinned deviation rather than a permitted alternative. From 1024 through 1279 px the feed occupies the available layout width and search, agent and people/observer surfaces open as header-controlled, mutually exclusive in-chat overlays positioned below the header; no rail resize handle is shown. At 1280 px and above the agent and people/observer rails are persistent, and the right rail width is resizable between the documented minimum and maximum, persisted locally per browser and re-clamped so the message column retains its minimum share. Wherever a side panel is transient, it is mutually exclusive with chatroom search. Every drawer, overlay panel and persistent rail scrolls within its own reachable region; content is never clipped without a reachable scroll surface.
- **[R24.33]** Workflow editor: < 1024 px shows a read-only canvas with a message to "switch to desktop to edit". Editing on mobile is out of scope for v1.
- **[R24.34]** Touch targets are ≥ 44×44 px; tested via the dev's responsive toolbar + a Playwright mobile-viewport smoke suite.

### 24.11 Errors and telemetry

- **[R24.35]** Typed error classes in `shared/errors/`:
  - `ApiError` (base) with `type`, `title`, `status`, `detail`, `instance`.
  - `AuthError`, `PermissionError`, `ValidationError`, `RateLimitError`, `NetworkError` — each a subclass.
- **[R24.36]** A global Vue `errorCaptured` handler routes:
  - `AuthError` → navigate to `/login`.
  - `PermissionError` → show a toast + stay on page.
  - `ValidationError` → already mapped by vee-validate; leave to form UI.
  - `NetworkError` / 5xx / unknown → banner "Reconnecting… retry in Ns" with exponential backoff.
- **[R24.37]** `console.error` is redirected (in production) to a lightweight error beacon: POST to `/api/csp-report` for CSP violations and `/api/frontend-errors` (future) for uncaught JS. The latter endpoint is out of v1 scope; v1 just `console.error`s.
- **[R24.38]** A toast service (`useToast()`) is the one approved channel for user-visible transient messages. Components never use `alert()` or write ad-hoc banners.

### 24.12 Testing strategy

| Layer | Tool | Target coverage |
|---|---|---|
| Pure units (composables, utils, schemas) | **Vitest** | ≥ 90 % |
| Components (presentational) | **Vitest + @vue/test-utils + Storybook play functions** | ≥ 80 % |
| Integration (views + mocked API) | **Vitest + MSW** (mock service worker) | critical paths |
| E2E | **Playwright** | golden-path flows per slice |
| Visual regression | **Playwright screenshots** on Storybook stories | design-system only in v1 |

- **[R24.39]** **No container component ships without at least one MSW-mocked integration test** covering its success + one failure path.
- **[R24.40]** E2E runs against `docker compose -f compose.test.yml` which stands up the full stack with a seeded fixture project.

### 24.13 Frontend security

- **[R24.41]** Markdown → HTML pipeline in one file: `slices/conversation/lib/renderMarkdown.ts`. Uses `markdown-it` → **DOMPurify** (complementing backend bleach per R13.14). Outputs a `v-html`-compatible string. No other file in the repo calls `v-html`.
- **[R24.42]** KaTeX, Mermaid, and syntax-highlighting run **after** DOMPurify, using DOM-mutation APIs that cannot re-introduce script nodes.
- **[R24.43]** Guest-link URLs contain the token in the path. The frontend strips tokens from Router history URLs after consumption (replace-state to `/c/<chatroom_id>`) so browsers don't leak tokens via `Referer` or history. The guest token is retained in memory (Pinia store) for the duration of the session to enable session-expiry rejoin links; it is never written to `localStorage` or any persistent client storage.
- **[R24.44]** CSRF: N/A in v1 (token in `Authorization` header, not cookies). If cookies are added later, double-submit CSRF is mandatory; a placeholder composable `useCsrfToken()` is reserved.

### 24.14 Build and bundling

- **[R24.45]** **Vite 5** with rollup output. One bundle per slice-entry-view lazy-loaded via dynamic `import()`; `@vue-flow/core` and `mermaid` and `katex` are isolated into their own chunks.
- **[R24.46]** Locale bundles lazy-loaded on demand; `en.json` is the only bundle-at-startup locale.
- **[R24.47]** Source maps emitted in production builds but served only to authenticated Admins via a private `/admin/sourcemaps/` path (or not served; the map file is kept for post-mortem).
- **[R24.48]** Bundle budget: initial page (login + root shell) ≤ 250 KB gzipped; per-view lazy chunk ≤ 200 KB. Violations fail CI (`bundlesize`).

### 24.15 SoC enforcement (CI gates)

The rules above are not aspirational. Each is enforced by an automated gate that fails PRs:

| # | Gate | Tool |
|---|---|---|
| 1 | Layer direction (views→composables→stores→api→transport, no reverse) | ESLint `eslint-plugin-boundaries` |
| 2 | Slice isolation (import only via `index.ts`) | ESLint `no-restricted-imports` rule auto-generated per slice |
| 3 | Transport isolation (only `shared/transport/*` and `slices/*/api/*` may import axios) | ESLint custom rule |
| 4 | `v-html` is allowed only in `renderMarkdown.ts` | ESLint `vue/no-v-html` + allowlist |
| 5 | No `alert` / `confirm` / `prompt` | ESLint `no-alert` |
| 6 | No global CSS outside `shared/styles/` | Custom checker script |
| 7 | Store must not import from `api/` of another slice | ESLint boundaries |
| 8 | Every view has at least one integration test | Vitest file-glob check |
| 9 | Bundle budget | `bundlesize` |
| 10 | Type coverage ≥ 95 % (no `any`) | `type-coverage` |
| 11 | Accessibility: no `role="button"` on non-buttons, labels on inputs | `eslint-plugin-vuejs-accessibility` |
| 12 | i18n coverage: no bare string literals in `.vue` template | Custom ESLint rule that ignores `shared/ui/` atoms |

A contributor who needs to bypass any gate files a documented exception in `docs/frontend-exceptions.md` with rationale — gates themselves cannot be disabled silently.

### 24.16 Vendor choices summary

| Concern | Pick | Alternative considered |
|---|---|---|
| Framework | Vue 3 + TypeScript | — (stakeholder) |
| Build | Vite 5 | — |
| State (server) | TanStack Query (`@tanstack/vue-query`) | Pinia alone (rejected: manual invalidation burden) |
| State (client) | Pinia | Vuex (legacy) |
| Routing | vue-router 4 | — |
| UI library | Element Plus | Naive UI (viable second choice) |
| Forms | vee-validate + Zod | Formkit (heavier) |
| Markdown | markdown-it + DOMPurify | marked (less plugin surface) |
| Diagrams | Mermaid | — |
| Math | KaTeX | MathJax (larger bundle) |
| Canvas (workflow editor) | `@vue-flow/core` | react-flow (wrong framework) |
| i18n | vue-i18n 9 | — |
| Testing | Vitest + Playwright + MSW + Storybook | Jest (rejected: Vite alignment) |
| API codegen | openapi-typescript-codegen | orval (heavier) |

---

## 25. Deployment (Docker Compose topology)

Services (all in one `docker-compose.yml`):

- `nginx` (TLS terminator, reverse proxy, static)
- `backend-web` ×N (FastAPI ASGI, Uvicorn, gunicorn supervisor)
- `backend-worker` ×M (Arq workers for RAG ingest, GraphRAG build, exports, housekeeping)
- `backend-ws` (can share with `backend-web` if running single-process; otherwise sticky-session WS node)
- `frontend` (served static by Nginx)
- `postgres` (with `pgvector` extension even if unused, for future flexibility; `pg_cron` extension for scheduled jobs)
- `redis`
- `qdrant`
- `neo4j`
- `minio`
- `vault`
- `egress-proxy` (custom FastAPI service on its own network; see §12.3)
- `mcp-sandbox-supervisor` (runs inside Docker-in-Docker or uses the host's Docker socket through a `docker-sock-proxy` with a restricted set of endpoints)

Networks:
- `smap_frontend_net`: nginx ↔ backend-web
- `smap_backend_net`: backend ↔ postgres/redis/qdrant/neo4j/minio/vault
- `smap_egress_net`: sandbox containers ↔ egress-proxy only

---

## 26. Open items deliberately left to implementation

These are points the current spec intentionally leaves to the implementation team, flagged here so they can be caught in design review:

1. ~~Exact JSON schema for the workflow `definition_json`.~~ **Done** — see `docs/workflow.schema.json` + `docs/workflow.schema.md`.
2. ~~Concrete Vault policy files.~~ **Done** — see `deploy/vault/policies/smap-backend.hcl`, `deploy/vault/policies/smap-rotation.hcl`, and `deploy/vault/README.md`.
3. gVisor installation playbook and fallback to Kata on hosts without gVisor support.
4. i18n copy deck (English baseline; content-design pass).
5. Which of Brave / Serper / Tavily / Google CSE to implement first as the `web_search` reference adapter (all four ship behind the same protocol; only the rollout order is open). **Stakeholder selection: Tavily (recommended); confirmation pending.**
6. OpenAPI contract generation and publishing pipeline (`uvicorn` + `fastapi --generate-openapi`).

---

## 27. Traceability

Every requirement `[Rxx.yy]` corresponds to a Q&A decision or a design recommendation. The mapping is maintained in `docs/traceability.csv` (columns: `requirement_id, section, summary`), which is **generated from this document** by `scripts/traceability.py` and is not edited by hand. Adding or renumbering a requirement means regenerating the file in the same change; `scripts/traceability.py --check` runs in the `repo-gates` CI job and fails when the committed file does not match this document. The same check verifies that every `[Rxx.yy]` cited outside this document — in backend or frontend source, in tests, or under `docs/` — names a requirement that exists here, so a removed or renumbered requirement cannot leave a citation pointing at nothing. Task dossiers under `docs/tasks/` and `docs/audits/` are excluded from that check: they are a historical record of what was true when they were written, not live documentation. In particular:

- Stakeholder Q&A items Q1–Q66 are each addressed; decisions marked "SKIP" (Q33) are deliberately absent.
- Items marked **Recommendation applied** in this document are: Q9 (Qdrant), Q22 (Vault + envelope), Q23 (permission matrix), Q36 (prompt strategies — §31), Q47 (WS+SSE), Q38 (sandbox), Q53 (loop detection), Q56 (audit scope).
- **[R27.01]** `docs/traceability.csv` is a generated artifact, complete by construction: it carries exactly one row per `[Rxx.yy]` defined in this document, and CI rejects a commit in which the two disagree. Traceability is therefore a property the repository enforces rather than a convention a contributor is asked to remember — the arrangement it replaces held for the chapters whose author happened to update the file and had drifted by 83 requirements across nine chapters by 2026-08-24.

---

## 28. Observer Agents

Added by the 2026-07-02 design session (construction plan: `docs/observer-agents/`). An **observer** is a chatroom agent binding role whose turns read the room but whose output is delivered privately to the room creator instead of the room. The creator may *release* an observation — publicly into the room, or privately into selected agents' contexts.

### 28.1 Roles and bindings

- **[R28.01]** A chatroom agent binding carries a role `normal | observer` (`chatroom_agents.role`, PG enum `chatroom_agent_role`, default `normal`). Observer output is never persisted as a room message and never emitted on the room WS channel.
- **[R28.04]** Observers wake via the existing `every_n_messages` and `silence_minutes` triggers; they are excluded from the @mention candidate set and from mention resolution (a smuggled observer id in `mention_agent_ids` is dropped silently). Observer wake-ups are exempt from the empty-room presence gate on both triggers (observer output is out-of-band), and the presence-gated wake-up notification is never sent for observer bindings.
- **[R28.10]** Non-creators receive only normal-role bindings from `GET /chatrooms/{id}/agents`; the creator (and admin) receive all bindings with roles.

### 28.2 Creator identity

- **[R28.02]** `chatrooms.created_by_user_id` records the creating user (backfilled from `audit_logs` `chatroom.created` rows, earliest actor wins). Rooms whose creator is NULL fall back to moderator semantics (project/org owner). `principal.is_admin` bypasses. Guests are always denied observer surfaces, including when `allow_guest_links` grants room read. Creator authority additionally requires current project or org membership: a `created_by_user_id` match no longer grants observer surfaces once the user holds no role in the project. Unbinding an observer is creator-gated like binding and role change. Guests receive neutral values (`created_by_user_id=null`, `disclose_observers=false`, `observers_present=false`) in the chatroom DTO.

### 28.3 Observations

- **[R28.03]** Observer output is persisted in `agent_observations` (never in `messages`) and is readable only by the room creator per R28.02 resolution.
- **[R28.05]** Observer turns read the room transcript, the bounded participant facts in [R13.74], and a bounded window of the observer's own prior observations folded into system context. Participant attribution uses the same supplied codes as the transcript, activity and authorized draft surfaces; the participant block does not alter observation confidentiality or turn recent activity into a complete population report.
- **[R28.12]** Observer turns reuse the per-(agent, chatroom) turn lock, trigger coalescing, and the standard turn rate limit; they differ from normal turns only in output routing. Observer bindings use a separate `observer_autostop_rounds` limit (default 50, hard cap 100) in place of `autostop_rounds`. Values of 0 or below are invalid and resolve to the default; there is no "unlimited" setting.
- **[R28.13]** The creator receives `observation.started / created / skipped / failed / released` on `ws:user:{creator_id}`; payloads carry ids only, bodies are fetched over REST. `observation.skipped` carries benign kinds (`no_input`, `empty_reply`, `withdrawn`); `observation.failed` carries error kinds.
- **[R28.14]** The creator can soft-delete an observation.

### 28.4 Release

- **[R28.06]** The creator can release an observation to the room; the result is a `sender_type=system` message with `metadata.type='released_observation'`, attributed to the creator, that then follows the standard broadcast and wake-up paths. The observer's identity is attached only when disclosure (R28.09) is on at release time.
- **[R28.07]** The creator can release an observation privately to one or more normal-role agents of the same room via the `pending_notify` queue (direct push — deliberately not gated by A2A `a2a_enabled` policy, because the act is creator-authorized). The room sees nothing. Waking the targets is opt-in per release; an explicit release wake bypasses autostop like a mention.
- **[R28.08]** Release accepts an optional content override; the stored observation is immutable. A release is single-shot (concurrent double release resolves to exactly one winner; the loser receives 409).

### 28.5 Disclosure and audit

- **[R28.09]** `chatrooms.disclose_observers` (default `true`) controls whether non-creators see a neutral "observers enabled" indicator. Only the creator can change it; the creator may change it without holding `RESOURCE_CREATE_EDIT` — creator authority is sufficient for a disclosure-only patch. Which agent observes, and any observation content, is never disclosed to non-creators regardless of the flag.
- **[R28.11]** Releases, observer bind/role changes, and disclosure changes are audited. Observation content never appears in audit metadata or logs.

### 28.6 Presentation blocks

- **[R28.15]** An observation carries an ordered `blocks` array (`agent_observations.blocks`, JSONB, default `[]`) alongside `content_md`. The block kinds are fixed in platform code; there is no authoring surface for a new kind. An observation with an empty `blocks` array renders from `content_md`, which is how every observation recorded before this requirement behaves.
- **[R28.16]** An observer-role binding's turn is offered a `present_observation` tool whose single argument is a block array validated against a schema built at turn assembly. A normal-role binding is never offered it. The last successful call in a turn wins. A turn that does not call it records `blocks = []` and the model's text as `content_md`. An observer turn that delivers blocks and no prose is **not** an empty turn: the observation is recorded with the blocks' serialisation as `content_md`, including when the turn's text synthesis failed, and the failure is marked on the observation rather than filed as a benign skip. Only a turn producing neither text nor blocks is skipped.
- **[R28.17]** Block kinds split into narrative kinds (`prose`, `key_points`, `timeline`), whose text the agent supplies, and computed kinds (`field_coverage`, `mandala_grid`, `attempt_table`), whose values the **server** computes at tool-invoke time from room-scoped aggregates. A computed block accepts no agent-supplied value; a tool call carrying one is rejected. Any `type_key` argument is an enum of the types reachable from the room's project ([R30.33]).
- **[R28.18]** A computed block's aggregate returns truncated participant codes, declared schema field names and counts only — never a display name, a login email, or any submission value. Its denominator is the number of submissions counted, never a participant population, and no block renders a participation or coverage rate.
- **[R28.19]** Every non-prose block carries a basis label drawn from a platform-authored catalogue, stating what the block rests on and what it cannot mean. The label is not suppressible by a tool argument, and it is included in the markdown serialisation stored in `content_md`, so it travels with a released observation ([R28.06]).

---

## 29. Prompt Assistant & Prompt Templates

Added by the 2026-07-05 design session (task dossier: `docs/tasks/2026-07-05-prompt-assistant-templates/`). An AI assistant embedded in the agent authoring flow helps users draft the agent's `system_prompt`; plain-text prompt templates are offered alongside. Both are configurable at platform, org, and personal scope.

### 29.1 Assistant and configuration scopes

- **[R29.01]** The agent create/edit view offers an AI prompt assistant as a side chat panel scoped to drafting the agent's `system_prompt`. The assistant has no tool access.
- **[R29.02]** Assistant configurations exist at three scopes: platform (Admin), org (Org Owner), personal (any verified Individual). Org and personal scopes hold at most one configuration per scope holder. Platform scope may hold multiple named configurations (presets); each has a name and description.
- **[R29.03]** A configuration comprises: assistant persona prompt (optional, ≤ 100 000 chars; when set, replaces the default assistant identity), assistant supplementary guidance prompt (≤ 20 000 chars), reference files, one pinned provider key owned by the configurer, model selection, per-user daily request cap, and an enabled flag. Platform-scope configurations additionally carry a name (≤ 100 chars) and description (≤ 300 chars).
- **[R29.04]** Effective-config resolution for a project: requesting user's enabled personal config → owning org's enabled config (org-owned projects only) → enabled platform config → assistant unavailable. Disabled configs are skipped.

### 29.2 Invocation and quotas

- **[R29.05]** Assistant calls MUST go through the provider router with the configuration's pinned key; key plaintext never crosses out of the worker call path (extends R7.15). Usage is recorded per R7.12 with null agent/chatroom attribution.
- **[R29.06]** Reference files: formats pdf/docx/md/txt; ≤ 5 MB per file; extracted text inlined into assistant context, hard total budget 200 KB per configuration; virus scan per R22.15.07 semantics before extraction.
- **[R29.07]** Assistant sessions are ephemeral (Redis, 2 h TTL, ≤ 40 messages); no server-side conversation history beyond the live session.
- **[R29.08]** Streaming to the browser uses the existing WS + Redis pub/sub transport; provider calls execute only in the worker.
- **[R29.09]** Per-user daily request caps are enforced per configuration; breach returns 429. Platform-scope configurations MUST have a cap (no unlimited).

### 29.3 Prompt templates

- **[R29.10]** Prompt templates (name ≤ 100, description ≤ 300, plain-text body ≤ 100 000) exist at the same three scopes with the same ownership rules; no variables, no versioning.
- **[R29.11]** The agent authoring view shows the merged template list grouped by source: platform + org (org-owned projects) or personal (user-owned projects) + the user's personal templates. Applying a template copies its body into the editor; no persistent link.
- **[R29.12]** An Org Owner may hide platform templates from their org's projects.

### 29.4 Audit and key hygiene

- **[R29.13]** All configuration, file, and template mutations are audit-logged (§17).
- **[R29.14]** All assistant/template API responses expose key metadata only; plaintext never (extends R7.03).

### 29.5 Configurable persona and platform presets

- **[R29.15]** The assembled assistant system message always includes a hardcoded reference-material-as-data framing after the persona (whether custom or default), regardless of the configuration source. This framing is not suppressible by any configuration field.
- **[R29.16]** Platform admins manage platform-scope configuration presets via dedicated CRUD endpoints. A preset is seeded `enabled=false` with no pinned key; the admin must configure a key and enable it before it becomes usable through the resolution chain.

---

## 30. Structured Activities

Added by the 2026-07-13 design session (task dossier: `docs/tasks/2026-07-13-activities-platform-core/`). A generic platform capability for typed, schema-validated, server-scored participant submissions within a room, on which education/research use cases are built as config + plugins + data. Note: "activity" here is a bounded context (structured participant tasks) and is distinct from the internal workflow DAG-node jargon in [R14.01]. This chapter also extends the bounded-context enumeration in [R3.04] with the `activities` context.

- **[R30.01]** The `activities` bounded context stores typed interaction events alongside free-text chat. An `ActivityType` registers a payload JSON Schema and a validator configuration; an `ActivitySubmission` is the authoritative record of one participant submission; an `ActivitySession` groups one subject's submissions within one `ActivityActivation` and carries a server-assigned monotonic attempt number. A subject has at most one session per activation, so re-running the same activity type in the same room produces a separate session with its own attempt sequence.
- **[R30.02]** An `ActivityType` has a `scope` of `project` or `platform`. A project-scoped type belongs to exactly one project and its registration requires Project Owner capability; `(project_id, key)` is unique among non-deleted project-scoped types. A platform-scoped type has no owning project, is created and edited only by platform admins, and its `key` is unique among non-deleted platform-scoped types. A registered payload schema must be well-formed JSON Schema; an in-process validator reference must name a registered validator. Key uniqueness is per scope, not per project's usable set. A project may author a type whose `key` matches a platform-scoped type it has opted into ([R30.33]); the platform permits this because a project-scoped copy of a shipped example is a supported outcome ([R30.28]). Both actions warn the acting Project Owner, and neither is refused. `scope` is the disambiguator: any surface that presents both populations together must distinguish them, and any rule, plugin, or validator that selects a type by `key` alone selects both.
- **[R30.03]** Scoring is server-side and authoritative. A submission's `is_valid`, `error_class`, and `sub_scores` are computed by the configured validator on the server; client-supplied score or attempt-number fields are never trusted or persisted.
- **[R30.04]** Every submission payload is validated against its `ActivityType` payload JSON Schema before persistence or validator dispatch; violations are rejected (422).
- **[R30.05]** A validator has one of three kinds: `in_process` (synchronous, a registered pure scoring function; first-party in-process validators are registered at app startup from a code site outside the `activities` context, keeping the context domain-free), `mcp`, or `webhook` (both asynchronous via a worker job that writes the result back). The `activities` context never imports the `agents` context; MCP/webhook composition is performed in the worker layer through the agents facade only.
- **[R30.06]** A submission carries two orthogonal states: `validation_status` (`pending`, `validated`, `error`) describing whether the validator ran, and `is_valid` describing answer correctness (defined only when `validated`). Async validations that never complete are swept to `error` by a watchdog.
- **[R30.07]** Webhook validators make outbound calls only through the egress proxy (host allowlist, resolved-IP screening, DNS-rebinding pinning, credential stripping) with a per-project rate limit and fail-closed authentication.
- **[R30.08]** On submission the context echoes a service-stamped SYSTEM message into the room transcript for readability; asynchronous validation results are not re-echoed. The `ActivitySubmission` remains the authoritative record. Clients cannot supply message metadata.
- **[R30.09]** Every activities endpoint is tenant-isolated: room-scoped endpoints gate through the room-access chain; project-scoped registration gates through project membership/ownership. No cross-context SQL joins.
- **[R30.10]** The context exposes a generic aggregation read model (per subject/session/room: counts, error-class distribution, latency statistics) for downstream dashboards, observers, and reactive rules.
- **[R30.11]** Type registration, submission, and validation emit audit events.
- **[R30.12]** The activities context emits a best-effort `activity` workflow signal at submission and at validation completion; the completion signal carries the final outcome (`is_valid`/`error_class`) and a server-computed rolling aggregate (numeric counts/latency over a bounded recent window keyed by error class). Emission never blocks or fails the submission or validation, and all signal fields derive from the authoritative record, not the client.
- **[R30.13]** The workflow engine supports an `activity_event` trigger type and an `activity_in_room` wait kind. Rules that gate on an aggregate threshold must branch via a condition node evaluating an SEL expression over the trigger payload (edge guards are not evaluated at runtime).
- **[R30.14]** Reactive automation for activities runs through the workflow engine, not the observer. Impasse detection and any pedagogical rule are project-authored SEL expressions and workflows; the platform ships no domain rule.
- **[R30.15]** Every agent's turn in a room that has activities may include a bounded, read-only context block of the room's recent structured activity events, in addition to the full chat history. Each row carries deterministic, server-computed facts (subject, attempt number, valid/invalid, error class) and never LLM inference. A row additionally carries a digest of what the participant wrote only when that submission's `ActivityType` sets `expose_payload_to_agent`; the platform governance policy ([R30.29]) is re-read at turn assembly and withholds every digest when it locks the field off, so consent withdrawn mid-round takes effect on the next turn rather than at the next activation. The block is coverage-gated: a room with no activity events gets none. This requirement is not observer-scoped — an earlier revision restricted the block to observer-role agents, which the agent-visibility follow-up removed, because a room-facing agent that cannot see what a participant submitted cannot respond to it. An activity type whose first-party coverage validator declares quoted fields additionally shows, on that type's rows, the values of at most three declared short text fields, each length-capped and reduced to one line, as the participant's own words after the participant marker; the server-computed description of the submission then precedes the marker, so a row still carries exactly one marker and server-computed text never contains participant words. Quoted values obey the same exposure gates as every other digest.
- **[R30.16]** The activity context is best-effort: a failure to read activity events degrades to no block and never fails the turn. The observer's diagnostic rubric is defined by its system prompt and tools (project config), not the platform.
- **[R30.17]** The frontend renders structured activities in the chatroom through a plugin host and a plugin SDK (`defineActivityPlugin`). The SDK surface gives a plugin only a host-mediated submit callback and scoped i18n; all network/session I/O is intended to flow through the host. A plugin cannot submit a score — the authoritative result is computed by the backend (server-side scoring authority holds regardless of the client). Enforced isolation of an untrusted plugin from session/network is the sandbox in [R30.19]; version 1 runs first-party trusted plugins in-process, where the surface is a contract rather than an enforced boundary.
- **[R30.18]** Activity types without a custom plugin are rendered by a generic JSON-schema form derived from the type's payload schema; unsupported schema constructs degrade to a labelled raw-input fallback rather than dropping data.
- **[R30.19]** The host↔plugin contract (host-mediated I/O, postMessage message kinds, no same-origin/network access for plugins) is fixed so that an isolating iframe sandbox for untrusted plugins can be enabled without rearchitecture. Version 1 runs first-party bundled plugins in-process; the sandbox enforcement for untrusted uploaded plugins is a documented future capability.
- **[R30.20]** An `ActivityType` may declare a `retention_days` horizon. When set, each submission of that type records a server-computed `retain_until = created_at + retention_days`; this pins the authoritative research record beyond its room's normal 60-day post-soft-delete purge by deferring that purge until the horizon lapses ([R8.12]). When `retention_days` is unset, submissions follow the room's normal cascade. `retain_until` is server-computed and never client-supplied.
- **[R30.21]** A room facilitator (the room creator; admins bypass) may activate exactly one `ActivityType` for a room at a time, and end it. Activation is persisted (at most one active per room) and broadcast on the room channel (`activity.activation.started` / `activity.activation.ended`); a room-scoped read endpoint exposes the current active activity so late-joining or reconnecting participants hydrate the same state. Starting is gated by room-creator capability — strictly stronger than the send-message floor; starting a different type while one is active is rejected until the current one is ended. The room creator may additionally delegate start and end authority to specific agents bound to that room ([R30.37]); no other user may hold it, and the room creator's own authority is never removed by a delegation. An activation may carry a round brief of at most 200 characters of plain text, set when it is started by the room creator or by a delegated agent ([R30.37]) and immutable for that activation; starting the type that is already running changes nothing and is reported as such.
- **[R30.22]** A submission is accepted only while an active activation for that exact activity type exists in the room; otherwise the platform rejects it. This is enforced server-side and holds regardless of the client, so a facilitator ending an activity stops further submissions and out-of-window data cannot enter the authoritative record. Participants do not open or close their own sessions: a participant's session is created by their first submission, bound to the activation in force, and closed by the platform when the facilitator ends that activation — or when an agent holding delegated control ends it ([R30.37]), which has the identical effect. A participant may separately declare themselves finished and undo it; the declaration is reversible, never blocks a further submission, and is cleared by one. The facilitator may read the number of finished and still-working participants for the running activation; that read is gated by room-creator capability and reports counts, never identities.
- **[R30.23]** A Project Owner may author, list, edit, and delete `ActivityType`s from a project-scoped management surface. Editing a type's safe metadata (`name`, `retention_days`) is permitted at any time. Editing its behavioral definition (`payload_schema`, `validator_kind`/`validator_config`) re-runs the same well-formedness and validator-scope checks as registration ([R30.02], [R30.24]), increments the type's `version`, and is rejected while any `active` `ActivityActivation` references the type. Editing never changes a type's `key`. Editing emits an `activity_type.updated` audit event and requires Project Owner capability. Deletion is a soft-delete (`deleted_at`) that also ends every `active` `ActivityActivation` referencing the type, and each affected room is notified (`activity.activation.ended`), so no room is left with an activation for a deleted type. Deletion emits an `activity_type.deleted` audit event and requires Project Owner capability. A soft-deleted type's `(project_id, key)` is freed for reuse (consistent with [R30.02]). A platform-scoped type is read-only to Project Owners: the project-scoped edit and delete surfaces refuse it. A platform admin may edit a platform-scoped type's `name`, `retention_days`, `expose_payload_to_agent`, and `echo_includes_content`, the fields a governance-policy conflict can involve, and may not edit its `key`, `payload_schema`, or `validator_config`. Admin edits emit `activity_type.updated` with the admin as actor.
- **[R30.24]** The authoring surface supports the `webhook`, `mcp`, and `in_process` validator kinds. The platform registers first-party in-process validators at startup from a code registration site outside the activities context; the surface offers `in_process` only while at least one such validator is registered, and an authenticated read endpoint (`GET /api/activity-validators`) lists the registered validator ids and their display titles as the single source the picker draws from. A `webhook` validator's URL is stored for proxy-only egress ([R30.07]); an `mcp` validator's `agent_id`/`binding_id` must reference agents/bindings within the same project; an `in_process` validator's config must name a registered `validator_id` plus that validator's required parameters (e.g. `exact_match` requires the payload `field` to compare and the `expected` value; `filled_count` requires a non-negative `min_filled` threshold), validated at registration and edit time ([R30.02], [R30.23]).
- **[R30.25]** An `ActivityType`'s `validator_config` is confidential to Project Owners. It may hold answer keys and, once sealed validator credentials exist, secrets. Project-scoped read surfaces omit it for non-owner callers, and it is never exposed on any room-scoped surface or realtime payload.
- **[R30.26]** A room participant obtains the rendering contract of an activity type — identity, key, display name, and payload schema, and nothing else — through the room-access chain rather than through project membership. The active-activation read and the activation-started broadcast carry that same projection and the activation's round brief, and a room-scoped read of a single type serves the cases where the broadcast was missed. A guest who satisfies the room's access tier is a full activity participant.
- **[R30.27]** The platform ships a first-party `filled_count` in-process validator that scores completeness rather than correctness: it counts the non-empty fields of a submission payload and reports `is_valid` against a configured `min_filled` threshold, exposing the count as `sub_scores.filled`. A threshold of `0` is legal and yields a collect-only activity whose submissions are always valid — the supported way to run an open-ended activity that has no answer key. The validator returns no configuration value in `sub_scores`, since `sub_scores` is participant-visible while `validator_config` is owner-confidential ([R30.25]).
- **[R30.28]** The repository ships at least one worked activity example — activity-type definitions plus an idempotent operator seeder (`python -m smap.examples`) and accompanying documentation — demonstrating both the custom-plugin and generic-form rendering paths ([R30.17], [R30.18]). Example content is repository data, not platform behavior: it is never registered automatically at startup, and the platform operates normally when the catalogue is absent. A platform admin may install a shipped example as platform-scoped activity types ([R30.32]); the seeder remains available for installing a project-scoped copy.
- **[R30.29]** A platform-wide activity governance policy constrains the three privacy- and retention-grade fields of an `ActivityType` (`expose_payload_to_agent`, `echo_includes_content`, `retention_days`). For each boolean the policy carries a default and a lock; for retention it carries a default and an upper bound. The policy is read and written only by platform admins, is versioned with optimistic concurrency, and every change emits an `activity_policy.updated` audit event recording previous and new values. When no policy row exists the platform behaves permissively, so installing the capability changes no existing behavior.
- **[R30.30]** The governance policy is enforced server-side at two points: when an `ActivityType` is registered or its behavioral definition edited ([R30.02], [R30.23]), and again when a facilitator activates a type in a room ([R30.21]). The activation check is what makes a tightened policy apply to types that already exist; the platform never retroactively rewrites a stored `ActivityType` to match a policy change. A refusal identifies the offending field so the facilitator knows a Project Owner must edit the type.
- **[R30.31]** Platform admins have a read-only, cross-project view of every registered `ActivityType` and every currently-active `ActivityActivation`, including each type's governance-field settings. Cross-context attributes (project and chatroom names) are resolved through batch facade reads, never SQL joins, preserving [R30.09]. The view is admin-only; it grants no create, edit, or deactivate capability. The view additionally permits installing shipped examples as platform-scoped types and editing an installed platform-scoped type's safe and governance fields; it grants no create, edit, or deactivate capability over project-scoped types.
- **[R30.32]** Platform admins may read the shipped example catalogue and install a course as platform-scoped `ActivityType`s. Installation is idempotent by key, records the installing admin as the audit actor of each `activity_type.created` event, and is never performed automatically. The catalogue is validated on read, with every field required, the payload schema well-formed and non-empty, and a validator config checked against the registered validator, so a malformed course file is diagnosed rather than installed.
- **[R30.33]** A platform-scoped `ActivityType` is reachable from a project only after a Project Owner opts that project in; the opt-in is the authorization record and is enforced server-side on activation, session opening, and submission, not merely in the type listing. Opting out ends that project's active activations for the type and closes its open sessions, affecting no other project. Opt-in and opt-out emit audit events.
- **[R30.34]** An activity plugin lays out against the width of the host-provided container, not the viewport, so the same plugin renders correctly in the chatroom rail, in a widened rail, and in the isolating iframe host of [R30.19]. The host declares the containment context; a plugin that cannot fit its preferred layout degrades to a single column rather than overflowing ([R30.18]).
- **[R30.35]** The repository may ship example **agent packs**: definitions of agents written to accompany a shipped course ([R30.28]), each declaring the course it targets and the activity type keys it is written for, and whether it is written to hold delegated activity control ([R30.37]); that declaration is advisory metadata shown at install, never an applied grant, since installing a pack creates no room binding. A user who may create agents in a project may install a pack into that project, which creates ordinary project-scoped agents plus one agent group and nothing else — no chatroom is created, no room binding is made, and no activity is activated. Installation is never automatic, records the installing user as the audit actor of each `agent.created` event, and is idempotent by agent name within the project. A pack names a preferred model provider but never a key: the provider is resolved at install against a key group the installer chooses, falling back to a provider that group carries, and installation is refused rather than partially applied when the group carries none. Pack content is repository data, not platform behavior: the platform operates normally when the catalogue is absent.
- **[R30.36]** A payload schema property may declare an explicit render order; the platform renders declared fields in that order and must not depend on the key order of the stored schema document, which the datastore does not preserve. A schema declaring no order renders in the order the stored document presents.
- **[R30.37]** A room creator may delegate activity start and end authority to an agent bound to that room, as a single grant scoped to an explicit allowlist of activity types. The grant is a property of the room binding, not of the agent: it confers nothing in any other room and is removed when the agent is unbound. It records the granting user, and an activation started under it records that user as its starting user together with the agent's identity, so the delegating human remains the answerable party and the facilitator's per-round reads are unaffected. A granted agent exercises the authority only through a structured tool call bounded to the allowlisted types; no text an agent emits, and no message any room participant sends, can start or end an activity. Both server-side gates that govern a facilitator's activation — type reachability ([R30.33]) and the platform governance policy ([R30.30]) — apply identically on the delegated path. Grant changes and delegated activations emit audit events identifying the agent. The platform imposes no rate, cadence, or completion precondition on a delegated agent; that is expressed in the agent's configuration, and the room creator's unconditional ability to end a round and revoke the grant is the control that remains.
- **[R30.38]** A row in the activity context block ([R30.15]) identifies its subject by a truncated opaque code, and the block carries a legend resolving each code appearing in it to that participant's display name. The code, not the name, stays on the rows: an agent reporting on a room is meant to quote the code back, and the legend is what lets an agent connect a row to a speaker in the transcript without turning the feed itself into a list of names. The legend resolves display names only — never the login-email fallback the transcript's speaker labels may use ([R13.33]) — because it names participants who may never have spoken, so that fallback would introduce an identifier rather than echo one; a participant with no display name is absent from the legend, leaving the bare code, which is where the block stood before legends existed. A guest's legend entry carries the same guest marker as its transcript label ([R13.33]). The legend is a claim about identity built from self-chosen text, so its syntax must not be reachable from inside a label ([R13.34]): one mapping per line, each name delimited, and every value interpolated into the block reduced to a single line with that delimiter removed. The block also states what it is — an incomplete recency window rather than a roster, which fields are server-computed, and which text is the participant's own — so an agent's own prompt is not the only thing standing between an opaque row and a wrong reading of it.

- **[R30.39]** An `ActivitySession`'s subject is either one person (a registered user or an anonymous guest session, [R5.04], or, for a game seat only, one seated agent, [R30.58]) or one group, never both and never neither; a group is a project Member Group ([R13.28]) or the room group ([R30.49]). A group session is created only by an accepted group proposal ([R30.41]); the per-subject rules of [R30.01] apply unchanged with the group as the subject, so a group has at most one session per activation and its own monotonic attempt sequence. A member's own individual session for the same activation is separate and unaffected.
- **[R30.40]** An `ActivityType` may declare `group_config`, whose absence means the type is individual-only. It carries the consent fraction as two integers; the approvals required of a pinned group of size `N` is `ceil(numerator * N / denominator)`, at least 1 and at most `N`. The fraction is validated at registration and edit, and `group_config` is a behavioural definition field under [R30.23]: an edit bumps the type's version and is refused while any activation of it is live, so a threshold never changes under a vote in progress. The platform does not define the fraction; the type does.
- **[R30.41]** A group submission is made by proposal. A member of a live Member Group of the room's project that is bound to that room, or, in a room group ([R30.49]), any participant other than the room creator, proposes a schema-valid payload while the type's activation is live. The proposal pins its voter set and its required-approval count at creation, so a later membership change alters neither. At most one proposal per (activation, group) is open at a time. It is accepted when approvals reach the requirement, rejected when the remaining undecided votes can no longer reach it, withdrawn by the proposer, or expired by time or by the activation ending — and once resolved it can never produce a submission. Acceptance creates exactly one submission in the group's session, recording the proposer, user or guest, as the submission's producer, and runs the unchanged validation, scoring, echo and audit path. Proposal creation, each vote, and resolution emit audit events carrying no payload content.
- **[R30.42]** A proposal's per-person votes are readable only by its pinned voters and the room creator. Neither the room broadcast nor the room echo carries the payload or any per-person vote. Agents may see, through the activity-state block ([R30.44]), for each group in the current activation whether it has an open proposal, that proposal's approval, rejection and undecided counts against its required approvals, and the outcome of proposals rejected, withdrawn or expired in that activation; no agent-visible surface carries a voter's identity, the proposer, a proposal's payload or any per-person dissent.
- **[R30.43]** A group subject appears in the activity context block ([R30.15], [R30.38]) under a truncated group code distinct from the participant code space, and the block's legend resolves it to the group's name under the same one-pair-per-line, single-line, delimiter-stripped rules every other legend value follows. The block states that a group row is one submission by several people rather than several submissions.
- **[R30.44]** **Activity state for agents.** Every normal and observer room turn includes a bounded activity-state block computed from server state: whether an activity is active in the room, its name, individual or group mode, consent fraction, start time, the round brief, elapsed minutes, time limit or its absence and remaining minutes, or else the most recently ended activity and its end time, or that none has been run; for the current activation the groups that have submitted and the proposal facts permitted by [R30.42]; and for an active individual activation the number of human participants other than the room creator connected now and how many of them hold a valid submission to it, or that this count is unavailable. It states that the count covers connected participants only and is not attendance, is capped at 30 group rows and 1,500 estimated tokens with stated truncation, and reads as unavailable rather than "not started" when the read fails. For a game type the block also carries the game section of [R30.54].
- **[R30.45]** **Activation notices.** Creating an activation and ending one each write one room system message visible to every participant, naming the activity but not who started or ended it. A repeated start of an already running type writes none. The message re-arms the silence clock ([R15.02]) but is not counted by `every_n_messages` and does not reset autostop, and it is delivered live to connected participants.
- **[R30.46]** **Time limits.** An activity type may declare a default time limit in whole minutes (1 to 180). A room creator may override it per type for a room, including setting no limit. Starting an activation resolves the room override, then the type default, then no limit, and records the limit and the resulting deadline on the activation; later setting changes do not move a running deadline. Editing a type's default time limit is a metadata edit and does not increment its `version`. Active activation reads expose the limit and deadline to participants and the facilitator.
- **[R30.47]** Every behavioral definition of an `ActivityType` (`payload_schema`, `validator_kind`, `validator_config`, `group_config`, `creativity_scoring`, `game_config`) is kept as an immutable revision keyed by type and `version`, written in the transaction that creates the version. Each submission records the `version` it was validated under. A revision is confidential on the same terms as `validator_config` ([R30.25]); the research export carries only the version number.
- **[R30.48]** An `ActivityType` may enable creativity scoring by naming a judge agent of its own project and a rubric for flexibility, originality and convergence. Each submission of such a type is then scored asynchronously, without affecting its validation or `is_valid`: fluency is the count of filled declared fields, and the other three are integer judgements from 0 to 4 with a short rationale, produced with the judge agent's key group and model in the submission's room. Each score records the provider, model and prompt version. The participant's answer is passed to the model as delimited data, and output that does not match the expected shape is rejected. Scores are visible to Project Owners on the dashboard and in the research export only; they never appear on a participant surface, in agent context or in a room event, and they drive no automation. The rubric is confidential as `validator_config` is ([R30.25]).
- **[R30.49]** **Room group.** When a group-mode activity type is live in a room where no live Member Group of the project is bound, or the room does not admit Member Groups, the room itself is one group, named after the room. Every participant who may send in the room, registered user or guest, other than the room creator, may propose for it. Its voter set is pinned at creation as the proposer and every human participant other than the room creator connected at that moment, a participant whose last connection closed within the last 30 seconds counting as connected. Votes and proposals record whether each person is a user or a guest. A room with a bound live Member Group never uses a room group.
- **[R30.50]** **Game activity types.** An `ActivityType` may declare `game_config`, whose presence marks it a game type and whose absence leaves every existing type unchanged. It carries the tile unit (component or character), the minimum set size, an optional limit on the sets a player may take apart in one turn, an optional limit on the sets a team may take apart in a round, a per-turn time limit, the rack size, for the component unit, whether sets are judged on placement, and the deal set and deal the type plays, and it is validated at registration and edit. `game_config` is a behavioural definition field under [R30.23] and [R30.47]: an edit bumps the type's version, is kept in its revision and is refused while an activation of the type is live. Unlike `validator_config` it is shown to participants, because it states the rules of play. A game type is neither individual nor group: it never triggers the all-submitted wake ([R15.28]), and the individual progress line of [R30.44] does not apply to it.
- **[R30.51]** **Game round.** A game activation runs one game for the whole room. Its roster is pinned at start as the human participants other than the room creator who are connected at that moment, together with the agents seated by [R30.58], with at least two seats and at least one human; without seated agents at least two humans are required. When the type names a deal, the start is refused unless the roster size equals the deal's seat count, and every activation of the type deals that deal's racks and pile order, assigning the racks to the roster at random. The platform keeps the draw pile, the shared table of sets and a version counter on the server, and accepts a play or a draw only from the participant whose turn it is and against the current version. A play must add at least one tile from the player's rack, keep every tile already on the table, and leave every set valid in the lexicon ([R30.55]) and at least the configured size, within the configured limits on sets taken apart. A play refused for an invalid set, a set of the wrong size or too many sets taken apart ends the turn as a penalty draw, and the refused attempt is recorded. A draw moves the top tile of the pile into the player's rack and ends the turn. Turns pass in roster order, skipping emptied racks, and a turn not completed by its deadline passes with an automatic draw, evaluated at the next request for the game. The round ends when every rack is empty, when its time limit is reached, or when the pile is empty and every participant who holds tiles has passed consecutively.
- **[R30.52]** **Open hands, hidden pile.** Hands are open to the room: every reader of a game, its participants, the room creator and any other participant who may read the room, is shown every seat's tiles, since the game is cooperative (decided 2026-12-27 after the first classroom trial, where players typed their racks into the chat). Only the seat's owner may play its tiles. The pile is never shown to anyone beyond its count. An agent reading the room is shown every seat's tiles as a human reader is, never a staged arrangement and never the pile beyond its count ([R30.54]). No hand or pile tile appears in a room broadcast or echo, an audit event, the research export or a log, and a request for a game the caller may not read is answered as not found. While it is their turn, the arrangement a player is staging is shown to the room's readers, and the tiles of a refused play are recorded and exported as the attempt of [R30.53]. Realtime events for a game carry identifiers and the version only, and a client rebuilds its view by reading.
- **[R30.53]** **Game records.** Each committed play, draw, penalty draw or automatic pass writes one submission in the acting participant's session, with a fixed payload and without an echo message, judge or wake, so that attempt numbers, the dashboard counts and the activity-state block continue to work. The server also keeps an append-only public move log of the sets added and taken apart, marking penalty draws, and an append-only record of refused plays with the proposed sets and the rule broken. The research export adds a per-game summary with the deal played, the public move log and the refused attempts, keyed by the round code and subject codes, and carries no rack contents beyond the tiles of refused proposals ([R33.10]).
- **[R30.54]** **Game state for agents.** For a live game, the activity-state block of [R30.44] states the round status, the turn number, the participant whose turn it is by code, the pile count, the sets on the table within the block's bounds, each participant's rack count, the sets taken apart against any limit, and the time remaining. It lists every seat's tiles and, for a seated agent, which seat is its own. A set of a game that judges placement is shown with its structure.
- **[R30.55]** **Lexicon.** The sets accepted in a game come from a lexicon supplied at deployment as read-only data outside the repository's tracked content, in which a set of component or character tiles maps to the character or word it forms. When it is absent, game types cannot be started and the rest of the platform operates normally. Each game records the lexicon version it was played under. For the component unit a lexicon may also record each character's structure, left-right or top-bottom, with its components in reading order. In a game whose type judges placement, a component set forms a character only when its components are in that order and it has that structure; a set whose components form a character only in another placement is refused like any invalid set, and the attempt is recorded as misplaced. A game that judges placement cannot start with a lexicon that lacks structure.
- **[R30.56]** **Game board.** The game board shows each committed set with the character or word it forms, every seat's tiles and count ([R30.52]), the time left in the round when it has a limit, the latest message of the agent that started the round while the game runs, the recent moves of the public move log without any drawn tile, the rules in force as short lines that are always in view, addressed to the reader as their own turn only when it is, the arrangement the participant on turn is staging, read only to everyone else, how many sets the reader's own staged play takes apart against the per-turn limit, and a summary when the game ends, which stays readable in the activity tab after the round ends until another round starts in the room. It does not reveal whether a staged set is valid before the play is sent. At the word level a player can reorder the characters of a set they are staging. In a game that judges placement, a player can set a staged component set to left-right or top-bottom and reorder its components, and every component set is shown in its structure. Every tile on the board can be copied to the clipboard by any reader.
- **[R30.57]** **Deal sets.** A deal set is supplied at deployment beside the lexicon and records the lexicon version and rules it was verified under. A deal is admitted to a set only when an automatic solver shows that a cooperative team can empty every rack under those rules and cannot do so without taking sets apart. A start is refused when the named deal is absent or its lexicon version or rules differ from the type's.
- **[R30.58]** **Agent seats.** A game type may allow agent seats. The room creator may mark a bound agent that is not an observer as a game player. A round started in a room under a type that allows agent seats seats every such agent besides the human roster. A seated agent is woken when its turn starts, at most once per game version, and plays or draws through tools that apply the rules of [R30.51] to its own seat, with one short sentence to the room. A seated peer binding's move is proposed inside its held reply and is played only when the teacher binding approves or modifies that reply ([R34.06]); a rejected or expired reply plays nothing and the turn deadline applies. The board marks an agent seat, and the research export records its subject kind as `agent`.

## 31. Agent Skills

Added by the 2026-07-16 design session (task dossier: `docs/tasks/2026-07-16-agent-skills/`). A Skill is a named, described, reusable instruction bundle — a `SKILL.md` body plus optional bundled files — that an agent loads on demand: only an index of names and descriptions rides in the system prompt, and bodies are fetched via a `read_skill` tool call. Bundles are interchangeable with Anthropic's Agent Skills format, the analogy the stakeholder drew at Q66 (formerly recorded at §9.2). This chapter supersedes §9.2 ([R9.04]-[R9.08], removed) — Q36's two modes both survive, with retrieve-on-demand re-based from a `prompt_strategy` enum onto the Skill aggregate. It also extends the bounded-context enumeration in [R3.04] with the `skills` context, narrows §1.2 and [R9.02] for skill-bundle export/import, and amends [R14.09] and [R15.22].

### 31.1 Concept and ownership

- **[R31.01]** A Skill is `(name, description, body, files[])`. `name` matches `^[a-z0-9][a-z0-9-]{0,63}$`. `description` is what the model sees in the index and determines whether a skill is ever selected; it is single-line, length-capped, NFC-normalized, and rejects control, bidi-override, and zero-width characters — it is third-party text entering the system prompt.
- **[R31.02]** Skill scope is one of `agent`, `project`, `org`, `platform`, fixed at creation and immutable. Changing scope means copying ([R31.06]).
- **[R31.03]** A skill name is unique per scope holder among non-deleted skills, **and unique across the set of skills bound to any one agent** ([R31.07]).
- **[R31.04]** `platform` scope is Admin-only for writes and ships empty; SMAP maintains no first-party skill catalogue. Reference examples live under `docs/skills-examples/`.
- **[R31.05]** Deleting a skill soft-deletes it for 60 days, consistent with [R8.12] / [R9.03]. Its bindings soft-delete with it and are restored with it ([R31.10]).
- **[R31.06]** A skill may be copied into any scope the actor may write. The copy is fully detached: no provenance link, no upstream sync.

### 31.2 Binding

- **[R31.07]** A skill takes effect on an agent only through an explicit binding, at every scope including `platform`: there is no ambient, inherited, or default-on skill. (Contrast [R29.12]'s org-level opt-out for prompt templates, which is inert text; a skill body is executed.) Binding is refused when the agent's bound set already holds that name.
- **[R31.08]** A binding is valid only while the skill's scope **contains** the agent, where containment is: `agent` — the skill's agent is this agent; `project` — same project; `org` — the agent's project is owned by that org (an org skill never binds into an individual-owned project); `platform` — always. Containment is proven at bind time and **re-proven at the start of every turn, on both the room and the headless paths**. A skill whose containment or tool requirements fail is dropped from that turn's index and snapshot, audited, and surfaced as an aggregated warning — the turn proceeds. Turn failure is reserved for authorization the agent cannot run without.
- **[R31.09]** A skill's tool requirements are **derived from its content** (any `scripts/` entry requires the code interpreter) unioned with any `requires:` declaration; a declaration alone is advisory and never the sole source. Binding to an agent lacking a required tool is rejected with 422 naming the tool, and the requirement is re-checked every turn ([R31.08]).
- **[R31.10]** Deleting a skill unbinds it from every agent **within the same transaction** and writes an audit event; a live binding never blocks deletion. Restoring within the retention window restores the bindings. The DB cascade is not the mechanism — it does not fire on a soft delete.
- **[R31.11]** Skill counts per scope are exposed to Admin, so the ratio of agent-private to shared skills can be audited against this chapter's premise.
- **[R31.26]** A sub-agent (§15.6) resolves skills under its parent's agent identity, so it sees exactly the parent's bound set — `agent`-scoped skills included. No binding rows are created at spawn; bindings are resolved at runtime, as MCP server bindings already are. Selective inheritance is not offered.

### 31.3 Index and retrieval

- **[R31.12]** Each bound skill contributes one index line (name + description) to the agent's system prompt, inside a delimited block framed as untrusted third-party content.
- **[R31.13]** The **rendered** index block is counted as fixed context, reducing the knowledge budget exactly as it reduces the space available to File RAG, and is capped by `agents.skill_index_token_cap` (default 3 000, hard maximum 16 000).
- **[R31.14]** Exceeding the index cap is rejected at bind time, at description update, and at cap lowering. The index is never truncated at turn time: a partial index misleads the model.
- **[R31.15]** `read_skill(name)` resolves against the turn's validated snapshot — never by re-querying — and returns the body plus the skill's file manifest. Output is budgeted in **tokens** against a fixed per-call allowance; an oversized body returns a character offset for continuation rather than a severed string. An unknown name is a tool error, not a turn failure.
- **[R31.16]** Bodies fetched within a turn are cached for that turn only; edits take effect on the next turn (the rule formerly stated as [R9.07]).
- **[R31.17]** Each `read_skill` invocation is recorded on the resulting message's metadata (§21.1) with the skill's id, name, scope, version, and body hash, so the bytes that executed remain identifiable although bodies are mutable in place. `read_skill` calls are not audited ([R31.25]).

### 31.4 Files, bundles, and the sandbox

- **[R31.18]** A bundled file has a kind: `reference` (text-extracted, readable via `read_skill`), `script` (staged for the code interpreter), or `asset` (opaque bytes, never staged).
- **[R31.19]** Bundle limits: ≤ 64 MB compressed, ≤ 128 MB uncompressed, compression ratio ≤ 100:1, ≤ 500 entries, ≤ 32 MB per file — **measured during decompression, never read from archive headers**. Entries escaping the bundle root — traversal, absolute paths, links, devices — are rejected, never sanitised, as are paths that are not NFC, collide case-insensitively, contain control characters or newlines, or are reserved on any supported filesystem. Only `SKILL.md`, `references/`, `scripts/`, and `assets/` are accepted. Frontmatter keys reserved for server-assigned state are rejected; unrecognized keys are preserved unmodified and never interpreted ([R31.29]).
- **[R31.20]** Every bundled file passes the malware scan before the skill becomes readable. A single quarantined file rejects the entire bundle: a skill is one semantic unit, and a `SKILL.md` referencing an absent file induces confabulation.
- **[R31.21]** Export produces a complete, deterministic bundle — stable ordering, no timestamps — over the authored byte set (`SKILL.md` body, file bytes, name, description, requirements, declared tools, and preserved unrecognized frontmatter per [R31.29]), so export → import → export is byte-identical. Server-assigned state is excluded from the export and never emitted into frontmatter.
- **[R31.22]** `scripts/` are staged into the agent's sandbox workspace under `/workspace/skills/{name}/` when the agent has the code-interpreter tool enabled, and are reported to the model as absolute paths.
- **[R31.23]** Skill scripts have **no network access**. The sandbox's egress isolation (§12.3) is not relaxed for Skills; a skill needing network I/O must use MCP (§12) or a local function. Import warns when a bundle's scripts appear to perform network I/O.
- **[R31.24]** Anthropic's `allowed-tools` frontmatter is parsed and displayed with an explicit not-enforced label, and never enforced. Tool authorization is the agent's own tool configuration (§12) alone; an uploaded file must never expand an agent's privileges.
- **[R31.27]** Skill content — `name`, `description`, `body`, `requires`, `allowed_tools`, `license`, file paths, and file manifests — is third-party text that reaches the model or the UI. Every field is validated at every entry point (API and bundle import) against the same rules, and no parsed field may reach a scope, owner, or identity column. `allowed_tools` and `license` are displayed, never enforced ([R31.24]), which makes them display-injection surfaces and subject to the same charset rules as `description`.

### 31.5 Audit

- **[R31.25]** Audited: skill create, update, delete, restore, copy, bundle import, export, bind, unbind, file create/update/delete, and turn-time resolution failure. Update events record the body hash before and after. `read_skill` invocations are not audited ([R31.17]).
- **[R31.28]** Bundle import is asynchronous and rate-limited per organization; a bundle is not readable until its import completes and its scan clears.
- **[R31.29]** `SKILL.md` frontmatter keys fall into exactly three classes. **Recognized** keys are parsed into the Skill's own fields. **Reserved** keys — those naming server-assigned state (`scope`, `source`, `version`, `created_by`, `bundle_sha256`) — are rejected at every entry point, because accepting one would let an uploaded file assign its own authority. Every other key is **unrecognized**: it is stored verbatim, never interpreted, and re-emitted unchanged on export ([R31.21]). Unrecognized keys are not an error — Anthropic's own published skills carry keys SMAP does not define, and rejecting them would make this chapter's interchangeability claim false.

---

## 32. Live Draft Context

An agent may read a room's **unsent** text — the chat composer draft and the in-progress activity worksheet — when the room creator has explicitly granted that binding the authority. Drafts are reported by the participant's own client, held only in Redis under a TTL, and read on demand through a tool; nothing about a draft is ever persisted, published, or pushed.

- **[R32.01]** A participant's client reports composer and activity-worksheet drafts as `draft.update` / `draft.clear` frames on the room WebSocket channel, throttled on the same window as `typing.start`. A draft frame publishes no room event, wakes no agent, does not re-arm the silence clock, and is not counted by `every_n_messages`.
- **[R32.02]** Drafts are stored only in Redis, keyed per (room, user, surface), under a TTL refreshed by each update and cleared on send, on submit, and on an explicit clear. No draft value is written to PostgreSQL, an export, the transcript, a notification, or audit metadata.
- **[R32.03]** `chatroom_agents.may_read_drafts` (default `false`) is a per-binding grant written by the room creator. A granted binding's turns are offered a `read_drafts` tool, capped per turn; an ungranted binding is never offered it. The grant is scoped to the room, dies with the binding, and confers nothing in any other room. Where no binding in a room holds the grant, the server stores no drafts for that room.
- **[R32.04]** `read_drafts` returns truncated participant codes, surface labels, entry ages and content — never a display name or a login email. An activity draft is withheld when its type's `expose_payload_to_agent` is false or while the platform payload policy withholds submission content ([R30.30]); the policy is re-read per call and an unreadable policy withholds. A draft is never readable on looser terms than the corresponding submitted payload.
- **[R32.05]** `chatrooms.disclose_drafts` (default `true`) controls whether non-creators see an indicator that drafts in this room are readable by an agent. Only the creator may change it, and may do so without holding `RESOURCE_CREATE_EDIT`. Which agent holds the grant, and any draft content, is never disclosed to non-creators regardless of the flag. Guests receive neutral values.
- **[R32.06]** Every `read_drafts` call is audited with the room, the agent, the granting user, the number of entries returned and the surfaces involved. Draft content and participant identifiers never appear in audit metadata or logs. Grant changes and disclosure changes are audited.

## 33. Teacher Dashboard

Added by the 2026-09-13 dossier `docs/tasks/2026-09-13-teacher-dashboard/`. Amended by `docs/tasks/2026-09-14-dashboard-workspace-scope/` (R33.01, R33.02) and `docs/tasks/2026-10-19-teacher-dashboard-redesign/` (R33.02, R33.05-R33.07, R33.10).

- **[R33.01]** The activities context exposes workspace-scoped aggregation methods (summary, time-series, watchlist) that query across all chatrooms in a workspace. These complement the room-scoped aggregation of [R30.10].
- **[R33.02]** A dashboard view presents project members with the status of each room in a workspace that they can open ([R13.32]), the current round's counts, time-series output charts, a watchlist of participants needing attention, and threshold alerts. The watchlist names participants by display name (never by login email) to every caller the dashboard admits, including participants who hold a project role; the research export ([R33.10]) and the project WebSocket ([R33.03]) never carry names. The view is lazy-loaded and does not affect the initial bundle budget. The entry point is the workspace card in the workspace list, not a global sidebar link.
- **[R33.03]** A project-level WebSocket channel (`ws:project:{project_id}`) delivers real-time activity events to authenticated project members. The channel never carries participant names, submission content, or payload values — only room identifiers, type keys, validity flags, and aggregate counts.
- **[R33.04]** The project WebSocket endpoint verifies project membership at connection time and re-checks on the auth watchdog interval. A revoked member is disconnected.
- **[R33.05]** A room's current round is its active activation, else its most recent ended activation, else none. Dashboard counts cover the current round only. With an active round, a room's status is green when the later of the round start and its last valid submission is at most 5 minutes old, yellow at most 15, and red beyond; red raises a stall alert. A room without an active round has an inactive status and raises no alert. Invalid, pending and errored submissions do not affect status.
- **[R33.06]** The watchlist population is the current round's present participants: subjects holding a session in the round, human message senders in the room since the round started, guest sessions seen since the round started, and principals online in the room, excluding Project Owners. A participant needs attention when they have no valid submission in the round, or none in the last 10 minutes while the round is active. In a group round the watchlist lists member groups. Participants with zero submissions are included.
- **[R33.07]** Dashboard reads, the project WebSocket and the research export refuse a soft-deleted project ([R8.11]). The project WebSocket admits exactly the callers the dashboard REST reads admit and re-checks on every auth watchdog tick.
- **[R33.10]** Project Owners, including Org Owners as computed Project Owners ([R8.08]), can export de-identified research data for a workspace. The export bundles activity submissions (payload, sub_scores, timestamps), observer observations (structured blocks), and chat transcripts into a single ZIP file. All participant identifiers are replaced by truncated subject codes (`activities/domain/subject_code.py`); no display name, login email, or full UUID appears in the output. The export is generated asynchronously via a background worker and delivered through a download link minted when the user downloads. The bundle's manifest declares a `schema_version`. Rooms and the workspace are identified by truncated codes (`r:` and `w:`), and every participant row and message carries a `subject_kind` of `user`, `guest` or `group`. A guest's code is derived from their guest session and is the same in every file. Submissions are written as one CSV per activity type, UTF-8 with a byte-order mark, with each declared payload field flattened into its own column alongside the raw payload. A ready export stays downloadable until its record expires, and the record expires before its file can be purged. The owner can re-open the latest export of a workspace from the dashboard or from its ready notification. Export authority is re-checked when the export is built and when it is downloaded. The bundle also contains `alerts.csv` ([R34.02]), `analyst_notices.csv` ([R34.04], [R34.05]) and `peer_reviews.csv` ([R34.06]), each UTF-8 with a byte-order mark and identified by the same room, agent and participant codes as the other files. Each submission row carries a truncated round code of its activation, the activation's start time and its round brief.

---

## 34. Classroom Agent Collaboration

Added by `docs/tasks/2026-11-09-classroom-agent-collaboration/`.

- **[R34.01]** A chatroom agent binding carries a classroom role `none | teacher | peer | analyst` (default `none`), set per room by whoever may manage the room's agents and audited. `teacher` and `peer` require binding role `normal`; `analyst` requires `observer`; a room has at most one `teacher`. Changing a binding's role between normal and observer resets its classroom role to `none`.
- **[R34.02]** An analyst binding's `present_observation` accepts an `alert` flag and a short plain-text reason. For each alert the platform records, once each, when the room creator first viewed it (the client reports an alert rendered on an open, visible surface: the observer panel or the dashboard alert list) and when and how the creator first acted on it (release, delete, the creator's next message in the room, or the creator's next activity start or end in the room); a release or delete of an alert with no recorded view records the view first. A room action closes every open alert in that room raised before it that the creator has viewed.
- **[R34.03]** The dashboard lists alerts, and the collaboration log lists analyst notices and peer reviews, only for rooms the caller created; admins see all. Alert, notice and review content follows the confidentiality of observations ([R28.03]).
- **[R34.04]** An analyst binding in a room with a teacher binding may send that teacher binding a notice with an error kind (`content | strategy`), an error description and a suggestion, optionally about a message of the room's teacher or peer agent. Notices are stored durably, wake the teacher binding through an autonomous trigger subject to autostop, and are capped at 3 per room per 10 minutes and one pending per subject message. Students never see a notice.
- **[R34.05]** The teacher binding records its reaction to a notice once, as `accepted | partly_accepted | declined` with a reason. A notice with no reaction 15 minutes after creation reads as `unanswered`. The teacher agent keeps the final say over what it tells the room.
- **[R34.06]** A peer binding's reply is never shown to the room before the room's teacher binding decides on it. Its turn streams nothing to the room and is offered only read-only tools, except that a seated peer may propose its game move ([R30.58]). The teacher binding's review turn sees the draft and the room transcript and decides `approve | defer | modify | reject` with a reason; `approve` posts the draft and `modify` posts the teacher's revised text, both as the peer agent; `reject` posts nothing and tells the peer agent; `defer` re-reviews after 1 to 10 minutes, at most twice. No decision within 60 seconds, a missing teacher binding, or a changed binding expires the reply unposted. A review posts at most one message. A modified text must not claim content it no longer contains; the peer agent is told of its replies the teacher modified, with the posted text, and agents reading the room see a modified reply marked as the teacher agent's revision.
- **[R34.07]** Every change of an agent's system prompt records a revision with its source (`manual | design | restore`) and actor. Users who may edit the agent can list revisions and restore one.
- **[R34.08]** A Project Owner can have a design agent of the project draft teacher and peer system prompts from a structured form on the workspace dashboard. The design agent runs on its own key group with no tools; its output is shown beside the current prompts and written only when the owner applies it, to both agents in one transaction, refused if either agent changed since the draft was shown. No LLM writes an agent's configuration.

---

*End of document.*

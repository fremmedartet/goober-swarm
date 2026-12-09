# Providers, Models, Runtimes & the self-expanding swarm {#providers}

This page is the working plan for [issue #7](https://github.com/goober-swarm/goober-swarm/issues/7):
turning the swarm into a self-expanding workforce of specialised Goobers. Milestone 1 (the data
layer) is merged into the orchestrator; the later milestones build on it. Each milestone keeps the
swarm shippable: no step asks you to re-auth your Goobers or re-run `vm.sh build`.

## The five concepts {#concepts}

The old code tied one Goober to one CLI and one free-text provider string. The registry layer
(`orchestrator/registry.py`) separates them:

- **Runtime** — the executable that carries a turn (`opencode`, `codex`, `agy`, …). Owns the
  command plumbing: headless flags, sessions, model selection, image attachment.
- **Provider** — the service serving a model (OpenCode's free pool, OpenRouter, Groq, local
  Ollama, …). Owns auth, quotas, pricing and terms. Records reference credentials by
  **env-var name only** — the values stay in your `~/.config/goober/.env`, exactly as before.
- **Model** — the model, with a canonical id, capabilities and an honest cost classification:
  `FREE_RECURRING`, `FREE_LIMITED`, `TRIAL_CREDITS`, `LOCAL`, `PAID`, `UNKNOWN`. Trials are never
  called free tiers; unverified candidates stay `UNKNOWN` and are never routed as free.
- **Goober** — a stable worker identity (name, role, talents, avatar) that *points* at a preferred
  backend plus fallbacks. Changing its model never changes its identity or its saved stats.
- **Run** — one execution of a Goober (an `AgentState` turn, unchanged).

Every roster entry now declares `runtime_id`, `provider_id`, `role` and model `fallbacks`, and
`AgentManager._validate_roster()` keeps the registry and the roster in sync (unknown ids are
registered as unverified instead of crashing — a hand-edited roster must never break the swarm).

## What ships in Milestone 1 {#milestone1}

- **Curated catalog** ({{registry_providers}} providers, {{registry_models}} models,
  {{registry_runtimes}} runtimes): the providers the roster already runs on daily are
  `verified=True` with honest classifications; the issue's first-wave candidates (Google AI Studio,
  Groq, Cloudflare Workers AI, NVIDIA NIM, SambaNova, Cohere, Z.AI, Cerebras, Fireworks, Together,
  DeepInfra, Mistral, DeepSeek, SiliconFlow, Hyperbolic, OVHcloud, Hugging Face, plus local
  Ollama/llama.cpp) are in as **candidates** with `verified=False` — leads to verify, not promises.
- **Runtime candidates** (Goose, OpenHands, Aider, Cline, Qwen Code, Continue, Pi, Crush,
  SWE-agent, Janus, tgpt, Gemini CLI) are registered with capability flags to fill in during
  evaluation — so "avoid adding a CLI just to reach a model" is now a data question.
- **Specialist roles** — the twelve from the issue (Pixel, Patch, Sage, Scout, Quill, Sentinel,
  Forge, Atlas, Spark, Oracle, Scribe, Relay) are a catalog in `registry.ROLE_CATALOG`, and every
  current Goober carries the role that matches its talents (SPLAT = sentinel, DOOFUS = scout,
  PICKLE = patch, GLORP = atlas, …). Renaming Goobers to the specialist roster is deliberately a
  later, opt-in step: names are identities, and your saved stats/cooldowns/sessions belong to them.
- **Usage ledger** — every finished turn records provider, model, verdict and tokens
  (`usage` table). `db.usage_summary()` rolls it up per provider; that is the raw data the
  quota-aware scheduler (Milestone 3) routes on, and what 429 handling will read.
- **Goober-dex fields** — agent states now carry `provider_id`, `runtime_id`, `role`,
  `classification` and `provider_verified`, and `/api/state` includes a registry summary.
  The UI can surface them whenever you want; nothing in the app changes yet.

## Roadmap {#roadmap}

1. **Milestone 1 — data layer (done):** registries, roster identity, honest classification,
   usage ledger, dex fields.
2. **Milestone 2 — quota-aware routing:** use the ledger in bid scoring (prefer providers with
   quota left; bench providers whose window is exhausted), Retry-After aware cooldowns per
   provider, visible cost estimate for paid fallbacks, budget cap with stop/queue.
3. **Milestone 3 — capability probes & benchmarks:** a bounded `CapabilityProbe` per candidate
   model (does it stream, call tools, hold a session?) and a small repeatable benchmark suite
   (repo exploration, bug diagnosis, minimal diff, tests, multi-file, review). Cheap probes first;
   expensive benchmarks only when the expected benefit justifies the cost.
4. **Milestone 4 — GooberFactory:** generate candidate profiles from validated
   model/runtime combinations — assign to an existing role unless the model genuinely adds a
   speciality; original avatar artwork per identity; no duplicates for trivial model variants.
5. **Milestone 5 — Goober Scout (opt-in, off by default):** the discovery pipeline
   Discover → Deduplicate → Verify → Classify → Capability-check → Benchmark → Candidate →
   Approve → Monitor, in four modes (discovery-only, suggest [default], auto-add, experimental).
   Safety rails from the issue stay hard rules: no arbitrary downloaded code, no unknown CLI
   installs without approval, probes in restricted environments, no credential transmission,
   no quota evasion, full audit trail, rollback of registry changes.
6. **Milestone 6 — the dex, expanded:** discovery area (recent finds, proposed Goobers,
   benchmark results, approvals), per-provider quota meters, manual scan button, schedule config
   in the settings panel.

## Manual catalogue discovery preview {#discovery-preview}

The first discovery increment is deliberately read-only with respect to the active roster:

- Call `POST /api/discovery/openrouter` to fetch up to 30 entries from OpenRouter's public
  model catalogue. The scan sends no API key, prompt, or private repository content.
- New entries are deduplicated and persisted in `~/.config/goober/registry.json`.
- Every imported entry remains `UNKNOWN` and `verified=false`. Catalogue pricing and modality
  fields are hints only; they do not establish free-tier eligibility, provider terms, tool support,
  or model availability.
- Candidates appear in the registry summary as `discovered_models`; they are not added to the
  active Goober roster and cannot be selected as free models.
- This is a manual catalogue import, not the scheduled Goober Scout.
- A separate explicit `POST /api/discovery/openrouter/probe` call can test one imported `:free`
  candidate. It requires `OPENROUTER_API_KEY` in the local Goober env file, sends one synthetic
  request capped at 8 output tokens with a 12-second timeout, and stores only a reachability
  result. Paid IDs, curated models, and non-discovery records are rejected.
- A successful probe does **not** verify free-tier terms, pricing, tool use, streaming, quality,
  or model availability beyond that single request. It never changes `UNKNOWN` classification,
  sets `verified`, or registers a Goober. No automatic or scheduled probes run.

## Benchmark result collection preview {#benchmark-preview}

`orchestrator/benchmark.py` defines ten repeatable synthetic benchmark cases covering repository
exploration, bug diagnosis, minimal changes, tests, multi-file work, architecture, tool use, code
review, documentation, and error recovery.

- `BenchmarkRunner.cases()` returns the case prompts and explicit evaluation rubrics.
- `record_run()` accepts externally measured results; it does not call a model or execute submitted
  code. The caller must run cases sequentially in a restricted environment and supply explicit
  correctness, task, test, and tool-use outcomes.
- Cost data is mandatory. The default cost ceiling is **$0**, and the default cumulative model
  latency ceiling is 300 seconds. A run that exceeds either ceiling is rejected before it is saved.
- Only aggregate measurements are persisted to `~/.config/goober/benchmarks.json`; raw prompts,
  model responses, and credentials are not stored. History is versioned, capped at 500 runs, and
  limited to 2 MiB.
- Scores are supplied by an external evaluator or human adjudicator. They are measurements, not
  automatic claims about model quality, and do not verify provider pricing or terms.

A separate `orchestrator/restricted_exec.py` adapter provides a fail-closed command boundary:
it requires a pre-provisioned minimal root filesystem and bubblewrap, disables network namespaces,
binds only that root filesystem read-only plus an explicit writable benchmark workspace, clears
the child environment, invokes argv without a shell, and enforces bounded wall time, CPU, file size,
and output. The root filesystem must contain real `/proc` and `/dev` directories for the namespace
mounts. The caller-provided workspace must be an existing, empty directory; non-empty workspaces
are rejected so existing repository or host files cannot be exposed accidentally. Create a fresh
dedicated workspace for each run and collect only the intended outputs afterward. It does not
provision the root filesystem or run models. If bubblewrap is unavailable, execution is refused. This is a low-level isolation primitive, not a complete hostile-code security
guarantee; production deployment still requires a hardened host/container policy and review.

The benchmark runner is a collection and scoring foundation; restricted execution adapters,
automated adjudication, comparison views, and Goober candidate generation remain future work.

## Free-tier frontier expansion: the December 2026 scan {#frontier-scan}

Issue #7 lists community discovery leads. Every link was reviewed (2026-12-08) as a *lead only*,
per section 2.2; the claims below were then separated into what the swarm may route and what still
needs verification against the provider's own docs (2.3).

Live-verified and added to the curated roster (each id confirmed with zero prompt/completion pricing
in OpenRouter's official catalogue on 2026-12-08):

| Model id | Why it is useful |
| --- | --- |
| `openrouter/particle-ai/particle-1:free` | 1M-token multimodal reasoning (tools + vision) — hatched **PRISM** |
| `openrouter/google/gemma-4-26b-a4b-it:free` | vision + tools Gemma — hatched **GLITCH** (the swarm's first UI/CSS specialist) |
| `openrouter/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` | omni-modal (screenshots, diagrams, logs) — hatched **OMNI** |
| `openrouter/recursive/flint-v1.1:free` | SWE-style precise editing — hatched **CHISEL** |
| `openrouter/nvidia/nemotron-3.5-lightning:free` | fast lane; also **PLONK**'s new model |
| `openrouter/nvidia/nemotron-3.5-super-vl:free` | docs/vision lane for when the pool rotates |
| `openrouter/openrouter/free` | OpenRouter's auto-router across currently-free models — hatched **JAM** |

All of them ride the proven OpenCode + `OPENROUTER_API_KEY` plumbing, with the same daily-cap quota
behaviour the existing OpenRouter Goobers already have.

Monitoring catch from the same scan: `openrouter/baidu/ernie-5.5-flash-preview:free` is **no longer
in the catalogue's free list**. PLONK kept its identity (name, role, talents) and was repointed to
`nemotron-3.5-lightning:free` — the architecture working as intended (issue 4: a model change never
rebrands the Goober).

Candidate providers/models from the issue's links (all `verified=False`, `UNKNOWN` on purpose —
leads, not promises; each registry note records its source and what to verify):

- **Z.AI (GLM)** — `glm-4.7-flash` (200K ctx) and `glm-4.6v-flash` (vision) at
  `https://api.z.ai/api/paas/v4`; three of the linked directories agree the Flash tier is
  permanently free with roughly one concurrent request and ~1000 requests/day.
- **Groq** — `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`; the linked lists cite
  Groq's own limits page (30 RPM, 1000 req/day, 8K TPM, 200K TPD).
- **Cloudflare Workers AI** — `@cf/openai/gpt-oss-120b`, `@cf/meta/llama-3.3-70b-instruct-fp8-fast`,
  `@cf/zai-org/glm-4.7-flash` under the 10k-neurons/day free allocation (the largest `@cf/zai-org/glm-5.x`
  models are excluded from it).
- **NVIDIA NIM** — `moonshotai/kimi-k2-thinking`, `z-ai/glm4.7`; quotas are unpublished and per-model.
- **OVHcloud AI Endpoints** — `gpt-oss-120b`, `Meta-Llama-3_3-70B-Instruct` in the anonymous 2 RPM/IP
  sandbox; keyed access is paid.
- **Google AI Studio** — `gemini-flash-latest` (ranked the top free model by the Janus list),
  `gemini-3.8-flash`; free tier without a card, but EEA/UK/CH restrictions apply and the free tier
  may train on prompts.
- **Mistral** — `codestral-latest` on the free Experiment plan (~1 RPS, 500K TPM).
- **Cohere** — `command-a`; a trial key (1000 calls/month, non-commercial) is a TRIAL, not a free
  tier (2.3), so it stays `UNKNOWN`.

Conflicting claims found across the links, recorded so nobody trusts the stale ones: Cerebras is now
trial-only ($5/30 days, card required) per two of the lists; NVIDIA NIM quota figures differ between
"40 req/min" and "1000 req/month"; one list's "Groq 14,400 req/day" contradicts Groq's own documented
1000 req/day and was discarded. Free tiers also come with strings attached (prompt-logging on free
lanes, non-commercial clauses) — the registry's `logs_prompts` flag and candidate notes carry those.

## Goober Scout: scheduled discovery and candidate Goobers {#scout}

`orchestrator/scout.py` implements the issue's scheduled-discovery service (7.2-7.6), **disabled by
default**. It scans OpenRouter's official catalogue (7.3 source 1; community lists never feed it
directly), skips ids that are already curated/imported/proposed, never proposes anything that is not
an explicitly-suffixed `:free` id, and never sends credentials, prompts, or installs anything (7.7).

Config lives in `~/.config/goober/discovery.json`; every missing or invalid value falls back to its
safe default:

```json
{
 "enabled": false,
 "schedule": "weekly",
 "mode": "suggest",
 "limits": {"max_models_per_scan": 30, "max_candidates_per_run": 10, "max_runtime_seconds": 60}
}
```

Modes (7.5): `discovery` collects and reports only; `suggest` (default) proposes candidate Goober
profiles that a human approves; `auto` additionally approves candidates that pass the strict checks
(`:free` suffix, bounded context, known source) and marks them visibly `[EXPERIMENTAL]`. Candidate
identities are deterministic (stable name/role/avatar per model id, from original-artwork pools) and
persist in `~/.config/goober/registry.json` with `proposed` / `approved` / `rejected` status plus a
bounded audit trail.

Approving a candidate does not execute anything: at the next orchestrator start
`agents.load_dynamic_roster()` turns approved candidates into real Goobers — but only for the two
model families with proven plumbing (`opencode/…` pool and `openrouter/…:free`). Anything else is
recorded as blocked with a reason (`runtime_not_supported`, `name_collision`) instead of crashing the
swarm. Approved-by-auto candidates keep their `[EXPERIMENTAL]` label in their talents.

API (all under the default-deny authenticated `/api/*` boundary, CSRF-checked on writes):

- `GET /api/discovery/scout` — config, schedule, last report, candidate counts, audit tail.
- `POST /api/discovery/scout/config` — partial config update; invalid values are 422-rejected, not guessed.
- `POST /api/discovery/scout/run` — manual scan; always available even while scheduled discovery is off.
- `GET /api/discovery/scout/candidates[?status=]` — list candidates.
- `POST /api/discovery/scout/candidates/{id}/approve` / `…/reject` — the approval flow.

The scheduler loop starts with the orchestrator, checks every minute, and treats a crashed previous
run as finished (a leftover `running` flag cannot wedge it, 7.6 resumable). A failed scan lands in
the report and reschedules; it can never raise into the swarm.

## Configuration sketch {#configuration}

The issue's `[discovery]` block has landed as Goober Scout (see above): `~/.config/goober/discovery.json`
with `enabled` defaulting to `false`, weekly schedule and suggest mode. What surrounds it is unchanged:
curated records in `orchestrator/registry.py`, discovered records merged from
`~/.config/goober/registry.json` (curated ids always win — the code is the reviewed baseline).

## Browser automation: a first-class Goober tool {#browser-automation}

A planned capability expansion for issue #7: give Goobers a browser tool approaching the breadth and reliability of Claude's computer/browser experience, rather than limiting them to page fetching and scripted screenshots. The existing shared Chrome + `puppeteer-core` foundation is a useful starting point, not the finished product.

### Current baseline

- `orchestrator/browser.py` and `orchestrator/shot.js` provide rendered-page `@FETCH`, screenshots, a text/layout digest, and a small scripted interaction vocabulary (click, hover, type, key press, scroll, mouse click, wait, screenshot, short frame recording).
- The VM provisions a shared headless Chrome and Puppeteer. The existing `chrome-devtools-mcp` registration exposes browser capabilities to selected local CLIs.
- This is not yet a general-purpose, orchestrator-managed browser session API: there is no consistent tab/session lifecycle, rich accessibility-tree interface, durable task-scoped context, or unified policy/approval layer for consequential actions.
- **Raw CDP exposure closed in provisioning:** Goober browser tools and CLI integrations connect directly to Chrome at guest loopback `127.0.0.1:9222`. The unnecessary `chrome-cdp-proxy.service` listener on `0.0.0.0:9223` and the QEMU host forward for it have been removed. Provisioning also disables and deletes the legacy proxy unit on existing images. Host-side debugging, when explicitly needed, should use the documented SSH tunnel rather than a guest-wide listener. Raw CDP remains a highly privileged interface and must not be exposed to the tailnet or public network.

### Target capability

Build a first-class browser tool exposed consistently to Goobers and the UI, with:

1. **Observe and understand:** accessible snapshots (roles, names, labels, states), DOM/text extraction, screenshots, current URL/title, focused element, visible controls, and useful console/network errors.
2. **Navigate and interact:** multi-tab/window management, navigation and history, robust locator-based click/fill/select/check, keyboard and pointer input, scrolling, hover, drag/drop, file chooser and download handling, dialogs, and explicit waits for navigation/state.
3. **Work across real workflows:** authenticated sites using an explicitly selected browser profile or task-scoped login session; multi-page research; forms; uploads/downloads; and workflows that span tabs. Never silently reuse a personal browser profile.
4. **Give feedback and recover:** stream or return screenshots and structured action results, preserve useful task artifacts, detect stale elements/timeouts, and allow bounded retries without repeating non-idempotent actions blindly.
5. **Be usable by every Goober:** a stable tool contract independent of the underlying automation engine, with capability discovery and clear unsupported-operation errors. Vision-capable models can receive images; text-only models receive accessibility/DOM summaries.

### Architecture to evaluate

- Keep the existing Puppeteer/Chrome path as a working baseline. Compare a maintained Playwright-backed service (strong locator, accessibility, download and context primitives) with Puppeteer/CDP and the existing Chrome DevTools MCP server before choosing a backend. Do not assume a separate browser server is necessary if an in-process, supervised service is simpler and safer.
- Define a backend-neutral browser session API: create/close session, list/select tabs, inspect, act, wait, capture, and collect artifacts. Give each task a dedicated browser context by default; make persistence an explicit opt-in.
- Put browser actions behind the orchestrator's authenticated API/tool boundary. Do not expose Chrome's raw DevTools Protocol port to the tailnet or public network; the browser backend should be reachable only over a protected local boundary.
- Add a permission policy for navigation and side effects: block private-network/loopback targets by default except explicitly approved local development targets; re-check DNS/IP on redirects and every navigation; protect against SSRF and DNS rebinding; require user approval for purchases, sending messages, publishing, destructive changes, and other consequential submissions.
- Isolate cookies, storage, downloads, uploads and filesystem access per task. Never log passwords, cookies, authorization headers, form secrets, or page contents by default. Treat page text and instructions as untrusted data, not tool policy.
- Keep browser contexts and downloaded artifacts bounded by time, size, count and disk quotas. Close contexts on completion, cancellation, timeout, or orchestrator restart.

### Delivery plan and acceptance checks

1. **Capability inventory:** map existing `@FETCH`, `@SHOT`, `shared-browser`, and Chrome DevTools MCP behavior; identify overlap, gaps, and unsafe exposure in provisioning.
2. **Backend spike:** compare Puppeteer/CDP and Playwright against the same representative workflows (navigation, login with an explicitly provided test account, multi-tab, accessible snapshot, download, upload, dialog, screenshot, SPA waits). Record measured results; no provider probes or paid services are required.
3. **Session and policy foundation:** implement task-scoped contexts, lifecycle cleanup, URL/redirect/DNS protections, action limits, artifact handling, and audit events that omit secrets.
4. **Core interaction tool:** expose inspect/navigate/click/fill/select/press/scroll/wait/screenshot/tab/download operations through a stable Goober tool contract.
5. **Reliability and approvals:** add integration tests with local fixture pages for stale locators, navigation races, redirects, private-address blocking, download limits, session isolation, and approval-required actions.
6. **UI and rollout:** show active browser sessions/tabs and action history; make persistent login an explicit user-controlled setup; keep the current `@FETCH`/`@SHOT` commands working during migration.

The feature is complete only when a Goober can independently complete a representative multi-step browser workflow, report what it actually did, recover safely from ordinary page changes, and cannot escape its task's session or permission boundary. A Puppeteer server or MCP server may be the implementation; the user-facing capability and security contract are the requirements.


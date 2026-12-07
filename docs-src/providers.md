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

## Configuration sketch {#configuration}

The issue's `[discovery]` block lands when Milestone 5 ships, adapted to the swarm's real config
format; `enabled = false` until then. What exists today is the registry itself: curated records in
`orchestrator/registry.py`, discovered records merged from `~/.config/goober/registry.json`
(curated ids always win — the code is the reviewed baseline).

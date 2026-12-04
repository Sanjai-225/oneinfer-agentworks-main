# Implementation Status

_Last updated: 2026-11-17 — Node architecture & UX milestone in progress (Phases 1-6 done). Previously (2026-11-15): Milestone 1 complete. **Milestone 2 implemented, validated and committed on `testing`**. One item is still open: live OpenAI and Anthropic *inference*, blocked because both provider accounts have no credit (not a code issue). Milestones 3–4 not authorized._

## AI Designer quality + quieter validation + short node names (authorized 2026-11-23): DONE on `testing` (not committed)

- **Problems only on Validate / Run.** Opening, importing, adding or generating nodes shows no problems. After
  Validate / Run, edits only *remove* fixed problems (background re-check); new ones appear on the next
  Validate / Run (`keepShownIssues` in `store/editorStore.ts`; toolbar chip hidden until then).
- **Short node names:** Click, Chat, Webhook, Form, Set, Transform, If, Loop, Array, Approval (others were short
  already); the node list has no "trigger" tag; a node card does not repeat its type when it equals its name.
- **AI Designer harness** (`app/services/designer_prompts.py`, generator, reviewer):
  - The model writes a `design` block first (goal, numbered requirements mapped to nodes, trigger choice,
    default `settings`, assumptions, limitations), then the workflow. Returned to the editor and given to Gemma.
  - Design rules: realistic sample data; every field filled; tunable values in one "Settings" node; maths and
    comparisons with deterministic nodes (never AI); AI results as JSON with a schema when used downstream; one End
    per outcome with a structured output; short action labels. A complete worked example (validated by a test).
  - Conversation: follow-up requests send the earlier requests and the canvas workflow; the designer updates it
    (keeping what was not asked to change) or starts a new one (`mode`). Node positions are kept on updates.
  - Gemma gets the whole conversation, the designer's interpretation (to verify, not trust) and the planner's
    warnings; new checks for defaults/usefulness and a severity scale. Correction rounds only for high/medium
    issues or missing requirements, and the correction sees the missing requirements explicitly.
  - Speed: an overloaded (503), rate-limited (429) or slow model fails over to the next model immediately (no SDK
    retry of the same model; SDK calls now have a time limit); per-role time limits (design 90 s, review 75 s).
- **AI Designer panel:** "AI Designer"; no example suggestions; reply card with the requirements checklist
  (Gemma's verdict per requirement), defaults you can change, steps, limitations, readiness and Undo; auto-growing
  input; the request goes with the conversation and the canvas.
- **Resilience:** when every model is only briefly unavailable (503/429) the model list is retried once after 4 s;
  a reviewer that could not run is reported as "not double-checked" (`review_available: false`) and never triggers
  a redesign.
- **Live before/after (same 3 requests, real Gemini/Gemma, both runs hit Google 503/429 overload):**
  invoice approval 40 s -> 32 s and from "would fail at run time" (read a field Merge never produces; Gemma had
  passed it) to runnable, with a Settings node and one outcome per decision; low-stock report 269 s -> 95 s with
  a Settings node; support triage 288 s -> 71 s with stated assumptions and limitations.
- Validated: backend **529 passed / 18 skipped** (new `tests/test_designer_harness.py`), ruff clean; frontend
  **137 passed** (new `tests/designerUx.test.tsx`), typecheck and lint clean.

## Validation quality + editor UX (authorized 2026-11-23): DONE on `testing` (not committed)

- **Validation (backend).** Every issue now has a stable `code` (`config.required`, `config.unknown_field`,
  `graph.cycle`, `ref.unknown_field`, ...), a `field` path in editor style (`fields[1].name`) and the editor's
  `field_label`; results carry `error_count`/`warning_count`.
  - Config messages are rewritten from Pydantic's developer text into the editor's labels, with the value given
    and a concrete fix where there is one (`'timeout_secs' is not a setting of HTTP Request. Did you mean
    'timeout_seconds'?`, `Method must be one of ... (got 'FETCH')`), in `app/validators/config_errors.py`.
    The same renderer is used at run time; a run-time error also names the `{{reference}}` that produced the bad value.
  - Stricter field rules: list fields (Filter/Loop/Array `items`) must be a list or a reference (text and empty
    values are rejected before the run); the HTTP URL must be a complete http(s) address; JSON Parse `source` must be text.
  - Graph checks rewritten in the planner (GraphValidator no longer used there): self-loops and duplicate
    connections are reported once on the edge; each loop is reported once with its path and the connection that
    closes it; unreachable nodes are reported per node; port typos get "Did you mean".
  - References: a `{{nodes.x.output.field}}`, `{{trigger.field}}` or `{{input.field}}` that reads a field the
    source does not produce is a **warning** with a suggestion (only for sources whose fields are known exactly);
    a node referencing its own output is an error.
  - Limits: 250 nodes, 1000 connections, 256 KB config per node. Issues are de-duplicated and sorted (errors
    first, then by node position). A registry test enforces that every field the editor marks as required is
    enforced by validation, and that every editor field exists in the config model.
- **Validation (editor).** Live validation (700 ms after an edit, stale answers dropped); a toolbar chip shows
  "Ready to run" / "N problems" / "N warnings". Problems appear under the field they belong to (red outline, count
  on the Parameters tab); the Problems tab groups them by node.
- **Saving without versions.** Saving overwrites the workflow; no version numbers anywhere (API responses,
  editor, list, execution history, `{{workflow.version}}`, Code node context). Internally a run keeps the
  snapshot it ran (for resume and history); snapshots no run uses are deleted on every save (no DB migration).
- **Per-node description field removed** (schema, editor, AI designer prompt); old documents still load.
- **Light theme only** (toggle, dark palette and widget `theme` attribute removed; a saved dark choice is cleared).
- **Left dock:** node library by default (also for new workflows); the AI Designer replaces it only while opened
  from the toolbar; a column beside the canvas (overlay only below 768 px). Fixed: the designer's header could be
  scrolled out of view on short screens.
- **Node navigation:** ← / → (and arrow buttons with "n / N") move the open configuration panel or expanded view
  to the previous/next node in run order, and centre the canvas on it.
- **Execution console:** the run list is a timeline (step markers, connectors that fill as steps finish and
  animate into the running step), a segmented progress bar, auto-scroll and "following the run" (until a step is
  picked); connections into the running node animate on the canvas. The node detail on the right is unchanged.
- Validated: backend **515 passed / 18 skipped** (new `tests/test_validation_quality.py`, 32 tests), ruff clean;
  frontend **130 passed** (new `tests/validationUx.test.tsx`), typecheck and lint clean; checked in a real browser
  (validation demo with field-level problems, keyboard navigation, live run timeline, AI Designer panel).

## Wait and Code nodes (authorized 2026-11-20): DONE on `testing`

- **Wait (`core.wait`, Logic & Flow):** duration or until a date/time; passes its input through. Short waits run
  inline; longer ones pause the run with a persisted timer (`wait_timers`, migration `0008`) that resumes the same
  execution, also after a restart. Cancel cancels the timer. The execution detail API returns `wait`; the editor
  shows "Waiting until ..." and re-checks the run when it is due.
- **Code (`core.code`, Logic & Flow):** user-written Python run only in the new `code-runner` container
  (`code-runner/`: stdlib HTTP server + per-run harness; numpy, pandas and 8 more libraries preinstalled).
  Sandbox: no secrets, internal network only, read-only fs, caps dropped except SETUID/SETGID, each run as its own
  slot user with rlimits and a wall-clock limit, everything of that user killed after the run, tini as PID 1.
  The runner runs only while Code nodes do: the backend starts the container when one runs and stops it after
  `CODE_RUNNER_IDLE_MINUTES` idle (a runner `docker compose up` started is stopped at the first idle check), through `docker-proxy`
  (tecnativa/docker-socket-proxy v0.4.1 with only start/stop allowed; create/exec/kill/inspect refused - checked
  against the real proxy). Never offered to the AI designer; `{{...}}` is not resolved in code.
- Engine: `raw_config_fields` and `designer_allowed` on node definitions; `ExecutionContext.can_pause`,
  `trigger_output`, `loop_context`; runner pause/resume generalised (approval or wait timer).
- Validated: backend **480 passed / 18 skipped**, ruff clean; frontend **118 passed**, typecheck + lint OK; real
  container: 11 sandbox checks passed (attack probes: network, secrets, root, memory/CPU/fork/file bombs, leftover
  processes); on-demand cold start ~8 s on Docker Desktop, warm run ~1 s.
- Open: `npm run build` could not be completed on the dev PC (out of memory: ~1 GB free RAM); k8s manifests do
  not deploy a code runner (Code nodes fail there with a clear "not running / could not be started" error).
- 2026-11-23: `CODE_RUNNER_MODE` (off/always/on_demand) removed: start-when-needed / stop-when-idle is the only
  behaviour, as originally asked. Without Docker a runner already answering at `CODE_RUNNER_URL` is used as-is.

## Node architecture & UX milestone (authorized 2026-11-17): IN PROGRESS on `testing`

Scope: seven-category library, Schedule Trigger removal, Click/Chat triggers, Human Approval (pause/resume),
visual data mapping with JSON/Table/Schema views, Gemini-only AI providers (OpenAI/Anthropic removed; OneInfer
deferred), runnable-first AI designer and Run validation. Delivered in 6 phases.

### Phase 1: seven categories + Schedule Trigger removal: DONE
- `NodeCategory` is now exactly `triggers, logic_flow, data_operations, ai, human_in_the_loop, tools_utilities,
  integrations`; `GET /api/registry/categories` returns all seven in display order, including empty ones.
  The node library shows empty groups (Integrations: "arrive with the upcoming Composio integration").
- Mapping: Merge moved to Logic & Flow, Date & Time to Tools & Utilities, HTTP Request stays a tool (Tools &
  Utilities). `core.manual_trigger` is relabelled **Click Trigger** (operation id unchanged; alias `click`).
- Schedule Trigger removed end to end: config/definition/executor, `engine/scheduler.py`, `services/schedules.py`,
  scheduler startup and readiness check, `/schedules` and `/schedule-preview`, `SCHEDULER_*` settings, `croniter`,
  frontend editor/section/API/types, deployment scripts. Migration **`0004`** drops `workflow_schedules` and
  `schedule_occurrences`. Saved workflows using it are reported via `legacy.py` (25 entries) and never run.
- Validated: backend 405 passed / 13 skipped, ruff clean; frontend 74 passed (1 schedule test removed, 1 category test added), typecheck/lint OK.

### Phase 2: Click Trigger and Chat Trigger: DONE
- Click Trigger: a **Run workflow** button on the node card and in its panel (`components/editor/TriggerControls.tsx`).
  `store.run` now refuses duplicate starts (busy or execution pending/running) and returns whether it started.
- Chat Trigger `core.chat_trigger` (config model, definition, example, executor, output inference): a message box on
  the node, in its panel and in the Run dialog. The run endpoint derives `trigger_type` (`chat` for chat workflows)
  and rejects empty messages with 422 before any execution is created. The editor's external-run watcher treats
  `chat` runs as editor runs.
- Tests: `backend/tests/test_chat_trigger.py` (6), `frontend/tests/triggers.test.tsx` (7).

### Phase 3: Human Approval with pause/resume: DONE
- `hitl.approval` (Human-in-the-Loop): config model, definition, example, executor returning `WAITING`.
- Runner refactor: `_prepare` / `_drive(start)` / `_pause` / `resume`. A paused execution keeps its id; resume
  rebuilds state from node rows, applies the decision (route `approved`/`rejected`, or fail on reject when
  configured) and continues. Oversized stored outputs make the resume fail clearly instead of guessing.
- `approvals` table (migration `0005`, RLS on PostgreSQL), `/api/approvals` (list, approve, reject; conditional
  update => exactly-once), `ExecutionDetail.approval`, cancel of paused runs, startup `resume_decided`.
- Planner: approval inside a loop body is rejected; old `unsupported:human_approval` nodes now suggest the new node.
- Frontend: polling settles on `paused`; `ApprovalCard` in the execution panel and on the waiting node;
  `store.decideApproval` resumes polling the same execution. The shared `DataViewer` (JSON/Table/Schema) was
  built here for the review data and is reused in Phase 4.
- Tests: `backend/tests/test_approvals.py` (9), `frontend/tests/approvalAndData.test.tsx` (11).

### Phase 4: visual data mapping, JSON/Table/Schema views: DONE
- **Node details view** (`components/editor/NodeDetailsView.tsx`): double-click a node (or *Expand* in its panel)
  for Input | Parameters | Output. Input lists every upstream node (connected first): real output from the
  current execution when it succeeded, otherwise the backend-inferred field skeleton labelled "not run yet"
  (no fabricated values). Output shows this node's result, error, skip reason or approval card.
- **DataViewer** (`components/editor/data/DataViewer.tsx`, helpers in `lib/dataView.ts`): collapsible JSON tree,
  table (arrays of objects → rows × columns) and schema (`items[].id  number`). Every key at any depth, array
  elements included, drags (or click-inserts) `{{nodes.<id>.output.<path>}}`; the execution panel uses it too.
- **Mapped values:** fields containing references show a chip per reference with its value from the latest run
  (`ReferenceStrip`); drops keep existing text and insert at the caret. No engine change was needed: the
  backend already resolves nested paths, indexes, quoted keys, several references and mixed text
  (`test_references_generated_by_the_visual_mapper_resolve`).
- Tests: `frontend/tests/nodeDetails.test.tsx` (9), backend expression test (1).

### Phase 5: Gemini-only AI providers (OpenAI and Anthropic removed): DONE
- Removed the OpenAI/Anthropic adapters (`ai/providers.py`), catalogue entries (`ai/catalog.py`), credential types,
  `OPENAI_API_KEY`/`ANTHROPIC_API_KEY` settings, `langchain-openai`, `langchain-anthropic`, `openai` and
  `anthropic` packages, env/doc/script references. Migration **`0006`** deletes stored `openai_api_key` /
  `anthropic_api_key` credentials (irreversible).
- `ModelTarget.provider` reports removed providers clearly ("The OpenAI provider was removed; choose a Gemini
  model"), so old saved workflows fail validation with an actionable message instead of a type error.
- The provider abstraction remains (`PROVIDERS`, `REMOVED_PROVIDERS`) so **OneInfer** can be added later (deferred
  by the owner: base URL, auth and model list still to be supplied). The editor's model picker is data-driven and
  now lists Google Gemini only. Local `backend/.env` may still hold the old keys; they are simply ignored.
- Fallback tests now use Gemini model → Gemini model. Live tests are Gemini-only.

### Phase 6: runnable-first AI designer and Run validation: DONE
- **Pre-run validation for the user** (`engine/planner.py`): AI nodes need a usable Gemini key (a matching
  credential, or the server key with `AI_ALLOW_PLATFORM_KEYS`), otherwise `MISSING_CREDENTIALS` with "Add a
  'Google Gemini API key' under Credentials…"; credentials of the wrong type are reported for AI and HTTP auth;
  `credential_ids_for_user` now returns `{id: type}`. HTTP requests to placeholder hosts (`example.com`,
  `*.invalid`…) get a warning. These checks run on save, validate, Run (422) and inside the runner.
- **Designer** (`services/workflow_generator.py`, `llm_service.py`, `api/workflow.py`): the generate endpoint
  passes a `DesignerContext` (the user's credential ids/types/names, server-key availability; never secrets). The
  prompt is runnable-first (Chat/Click triggers with sample input, no integrations, no placeholder URLs, Gemini
  for AI, `hitl.approval` for approvals, credential ids only from the provided list). Invented credential ids are
  removed and the user's own Gemini credential is filled in deterministically. Placeholder URLs are sent back to
  the designer to fix; missing keys are never "fixed" but reported as `execution_readiness.needs_setup`. A review
  correction that would make a runnable design unrunnable is rejected. Mock designs are all runnable.
- **Editor:** the AI chat shows "Ready to run" only when the design is runnable for this user, otherwise "Needs
  setup" (keys) and "Problems in the design". Starter prompts are runnable examples (summarize, extract JSON,
  filter, total calculation, refund approval, loop). The toolbar Run button, the Click/Chat trigger buttons and
  `store.run` re-validate first (`store.prepareRun`); problems block the run and open the Problems tab.
- Tests: `backend/tests/test_designer_runnable.py` (7), updated `test_ai_nodes.py`; `frontend/tests/runValidation.test.tsx` (2), `components.test.tsx`.
- **Follow-up (owner decision, 2026-11-17):** `AI_ALLOW_PLATFORM_KEYS` now defaults to **false** everywhere, so AI
  nodes must select the user's own Gemini credential; a node without one is blocked before Run. The server's
  `GEMINI_API_KEY` remains the AI designer's key. Slow runs now show progress ("Running…", elapsed time and an
  "AI calls are retried automatically" hint) instead of a frozen "Sending…".

## Docker deployment (authorized 2026-11-18): DONE on `testing`

- Two images, one `docker-compose.yml` at the repo root: `migrate` (one-off schema job) → `backend` (FastAPI, one
  uvicorn worker, healthcheck) → `frontend` (Next.js standalone, same-origin `/api` proxy). Optional `caddy`
  HTTPS proxy behind `--profile https` (`deploy/Caddyfile`, `deploy/caddy.env.example`).
- Separate env per container: `backend/.env.docker` (secrets, Supabase `DATABASE_URL`, public URLs; backend +
  migrate) and `frontend/.env.docker` (`BACKEND_URL` only). Both git-ignored; `*.env.docker.example` templates.
  `.dockerignore` keeps every `.env*` and local DB out of the images; backend image sets `AGENTIC_FLOW_NO_DOTENV=1`.
- `next.config.mjs`: `output: 'standalone'` only when `NEXT_OUTPUT_STANDALONE=1` (set in the frontend Dockerfile).
- `scripts/deploy_migrations.py`: destructive migrations are allowed automatically only on an **empty** database
  (first `docker compose up`); databases with data still require `--allow-destructive`. Tests:
  `test_deploy_migrations_applies_destructive_revisions_to_an_empty_database`,
  `test_deploy_migrations_still_refuses_destructive_revisions_on_existing_data`.
- Docs: "Docker (recommended)" section in `docs/PRODUCTION_DEPLOYMENT.md`.
- **Validated locally (Docker Desktop 29.9.3, SQLite try-out volume):** stack builds and starts; migrate applied
  0001→0006; `smoke_test_deployment.py` 11/11 passed (sign-up, manual run, webhook, hosted form, tenant isolation);
  frontend `/api` proxy and `/health` OK; no secret value found in either image's files, history or metadata;
  frontend container env holds no secrets. Not yet run against Supabase or with the Caddy/HTTPS profile.

## Hosting-platform deployment setup: REMOVED (2026-11-17, `testing`)

- The Render and Vercel setup was removed at the owner's request; the project runs locally without either platform.
  - Deleted `render.yaml`, `frontend/vercel.json`, `docs/DEPLOYMENT_READINESS_REPORT.md`; dropped the `RENDER_EXTERNAL_URL` fallback for `PUBLIC_BASE_URL`, the `VERCEL`-only branches in `frontend/lib/backendUrl.ts` and `frontend/scripts/check-env.mjs`, the Render/Vercel checks in `scripts/check_deployment_config.py` (and its PyYAML dev dependency), and `.vercel` ignore entries.
  - Kept (platform-neutral): PostgreSQL/Supabase support, RLS migration `0003`, the production config gate, `/health/ready`, configurable CORS, and the scripts in `backend/scripts/`.
  - `docs/PRODUCTION_DEPLOYMENT.md` is now a platform-neutral production configuration reference.
- **Validated locally:** backend 415 passed / 13 skipped, ruff clean; frontend 74 passed, lint/typecheck/build OK; frontend↔backend verified on localhost (proxy, `/health`, CORS).

## Milestone 2 — AI Agent, providers, AI Generate, triggers, flow nodes: VALIDATED (one external item open)

All phases (0–7) are implemented, every workflow A–I passes end to end on a real running stack, and cross-provider fallback is verified **live**.

**Open item:** OpenAI and Anthropic inference. With the configured keys:
- **Accepted:** live connection tests list all catalogue models (`gpt-6-astra`, `gpt-6.1-sol`, `gpt-6.1-terra`, `gpt-6-luna`; `claude-opus-5-5`, `claude-sonnet-5-5`, `claude-haiku-5-5`).
- **Blocked:** every generation request is refused for billing. OpenAI returns 429 "You have no credits remaining", and Anthropic returns 400 "Your credit balance is too low". The raw provider SDKs fail the same way.

**To close it:** add credit to both accounts, then run `python scripts/compare_ai_models.py --providers openai anthropic` and `python -m pytest -m live tests/test_ai_live.py -s`.

### What was built (per phase)

| Phase | Result | Status |
|---|---|---|
| 0 Stabilization | Milestone 1 fix list (a)–(f): predictable ids with "did you mean" suggestions, output fields before the first run, no Set placeholders, readable conversion errors, classified Gemini errors, typed JSON editors | Implemented and tested |
| 1 Cleanup | 24 design-only types removed from the registry; legacy map (`registry/legacy.py`); legacy workflows preserved and never remapped; designer and reviewer prompts generated only from executable operations; reviewer gets deterministic planner facts and can never pass an invalid plan; mock designer emits only executable workflows; design-only toggle removed | Implemented and tested |
| 2 Providers | `app/ai/`: verified catalogue, LangChain adapters (ChatOpenAI on the Responses API, ChatAnthropic, ChatGoogleGenerativeAI), router with bounded retries and eligible-only fallback, error normalisation, usage records, provider credentials (encrypted, masked, editable, real connection test), platform keys opt-in in production | Implemented. Gemini live-tested; OpenAI and Anthropic **not live-tested** |
| 3 Agent | `ai.agent`: LangGraph `StateGraph` with a guarded tool loop; secure tool registry with 6 real tools; allowlist and policy enforcement; structured output with jsonschema validation and bounded repair; all limits; traces with no chain-of-thought | Implemented and tested; live on Gemini |
| 4 AI Generate | `ai.generate`: text or schema-validated typed JSON; no tools, no fallback | Implemented and tested; live on Gemini |
| 5 Triggers | Form Submission Trigger (public page, validation, honeypot, rate limit, size cap, rotation) and Schedule Trigger (DB-driven scheduler, DST-aware, misfire policy, unique-claim duplicate protection); workflow active flag | Implemented and tested; live in E2E |
| 6 Flow nodes | Switch (dynamic case ports), Merge (sequential synchronisation), Loop Over Items (real per-item body execution), Date & Time, Array | Implemented and tested; live in E2E |
| 7 | End-to-end verification, docs, `.env.example`, pinned requirements | Done (see the results below) |

- **Active library:** 9 → 18 executable operations; all 24 design-only types removed. Detail: `docs/NODE_CATALOGUE.md`.
- **New operation ids:** `ai.generate`, `ai.agent`, `core.form_trigger`, `core.schedule_trigger`, `core.switch`, `core.merge`, `core.loop`, `core.datetime`, `core.array`.
- **Migration:** `0002` adds `workflows.active`, `credentials.updated_at`, `ai_usage_records`, `workflow_forms`, `workflow_schedules` and `schedule_occurrences`. It is auto-applied on startup.
- **Docs:** `docs/NODE_CATALOGUE.md`, `docs/AI_PROVIDERS_AND_AGENT.md`, `docs/TRIGGERS.md`, and an updated `docs/MASTER_IMPLEMENTATION_PLAN.md`.

### Verified provider models (2026-11-15)

| Provider | Models | Evidence |
|---|---|---|
| Gemini | `gemini-3.5-flash` (default), `gemini-3.5-flash-lite`, `gemini-3.8-flash` | Live `models.list` plus real calls. Tool calling succeeded on 3.5-flash and 3.5-flash-lite. 3.8-flash succeeded for structured generation but returned 504/503 "high demand" on tool calls during verification. |
| OpenAI | `gpt-6-astra`, `gpt-6.1-sol`, `gpt-6.1-terra`, `gpt-6-luna` | Official model docs only; **not live-tested** |
| Anthropic | `claude-opus-5-5`, `claude-sonnet-5-5`, `claude-haiku-5-5` | Anthropic models reference only; **not live-tested** |

`gemini-2.5-pro` and `gemini-2.5-flash` were removed: `models.list` still lists them, but generation returns 404 "no longer available to new users".

### Final verification results (2026-11-15)

**Backend**
- `python -m pytest -q`: **387 passed, 11 skipped**. The 11 skips are `live`-marked tests, not selected by default. Inference in the default suite is mocked (`tests/fake_llm.py`).
- `python -m pytest -m live tests/test_ai_live.py tests/test_generated_workflow.py tests/test_http_node.py`: **5 passed, 6 skipped**.
  - Passed live: Gemini AI Generate (structured), Gemini Agent with real `data_aggregate` + `calculator` calls, Gemini connection test, Gemini AI designer, HTTP node against httpbin.org.
  - Skipped: the OpenAI ×3 and Anthropic ×3 live tests (no keys).
- `python -m ruff check app tests alembic/env.py`: clean.
- `ruff format --check`: 79 files would be reformatted. No formatter is configured or enforced in this repo, so nothing was reformatted.

**Frontend**
- `npm test`: **59 passed** (6 files).
- `npm run typecheck`: OK.
- `npm run lint`: OK, with the 1 pre-existing font warning only.
- `npm run build`: OK, including the new `/forms/[formId]` route.

**Migrations**
- Fresh DB: upgrade → downgrade to 0001 → upgrade OK.
- A **copy** of the real dev DB upgraded 0001 → 0002. Its 2 workflows, 8 versions and 4 executions are preserved and all workflows are active.
- On that copy, the old AI-designer workflow keeps its legacy operations (`llm_agent`, `database_query`, …) and each is reported as a removed type. The Milestone 1 workflow is still valid.

**End-to-end**
- **Setup:** real uvicorn backend (dev-DB copy, SSRF protection on, scheduler on) plus a production Next.js server. Real httpbin.org, live Gemini, and the real public form URL through the frontend proxy. Scripts are kept outside the repo.

| Workflow | Result |
|---|---|
| A deterministic regression | PASS: both branches, real HTTP, typed output |
| B AI Generate | PASS: LIVE Gemini, typed JSON, usage recorded, history |
| C Agent task 1 | PASS: LIVE structured classification |
| D Agent task 2 | PASS: LIVE `data_aggregate` executed, validated args, structured result. The re-run also exercised a LIVE fallback (primary 429 quota → fallback) |
| E Agent, multiple tools | PASS: LIVE `data_aggregate` → `calculator` → `datetime`, 4 iterations, bounded |
| F Form | PASS: public page served, invalid → 422 and no run, valid → run on the correct branch (high/low) |
| G Schedule | PASS: the real scheduler fired at the configured minute, LIVE AI Generate, state persisted, next run advanced, one execution per occurrence; the schedule survived a backend restart |
| H Switch + Merge | PASS on the re-run, after fixing a defect found by the first run (below) |
| I Loop | PASS: the body ran once per item, results collected |
| Security | PASS: workflow, execution, form and credential isolation; SSRF blocked on the live server; API key masked, never in execution records or server logs; another user cannot use the credential |

**Defects found by live verification and fixed (with regression tests)**
1. **Switch:** all cases were resolved before evaluation, so a later case's missing field failed the node even after an earlier case matched. Cases are now resolved lazily per case.
2. **Provider error classification:** a connection reset surfaced as aiohttp `TransferEncodingError(code=400)` and was treated as a non-retryable HTTP 400. Transport errors are now classified first, as retryable and fallback-eligible.
3. **`data_aggregate`:** Gemini sent records as JSON strings because list items were untyped. Items are now explicitly typed, and JSON-encoded records are decoded strictly.
4. **Model catalogue:** removed `gemini-2.5-*` (404) and made `gemini-3.5-flash` the default.
5. **Frontend schedule preview:** it crashed while an invalid time zone was being typed. Formatting is now safe.

The second full E2E run hit the Gemini **free-tier daily quota** (429 `RESOURCE_EXHAUSTED`) on `gemini-3.5-flash`. The router classified it correctly, retried within bounds and reported it. The affected checks were re-run with `gemini-3.5-flash-lite` and passed 6/6.

### Final validation with configured provider keys (2026-11-15)
- **Backend:** `python -m pytest -q` gives **391 passed, 13 skipped** (the opt-in live tests). Ruff is clean.
- **Frontend:** 59 tests passed, typecheck OK, lint shows only the pre-existing font warning, production build OK.
- **Live:** `python -m pytest -m live tests/test_ai_live.py tests/test_generated_workflow.py tests/test_http_node.py` gives **9 passed, 4 failed**.

  | Live check | Result |
  |---|---|
  | Gemini (`gemini-3.5-flash-lite`) AI Generate | PASS (structured) |
  | Gemini Agent with real `data_aggregate` + `calculator` calls | PASS |
  | Connection tests: OpenAI, Anthropic, Gemini | PASS (all keys accepted; models listed) |
  | Cross-provider fallback OpenAI → Gemini | PASS (OpenAI billing failure; reason recorded) |
  | Cross-provider fallback Anthropic → Gemini | PASS (Anthropic billing failure; reason recorded) |
  | AI designer | PASS |
  | HTTP node against httpbin.org | PASS |
  | AI Generate + Agent on OpenAI `gpt-6.1-sol` | FAIL: billing only ("no remaining credit or quota") |
  | AI Generate + Agent on Anthropic `claude-sonnet-5-5` | FAIL: billing only ("no remaining credit or quota") |

- **End to end:** the A–I suite on a fresh migrated copy of the dev database gives **29/29 PASS**. Workflow C ran with an OpenAI primary and a Gemini fallback, and switched live with the reason recorded.
- **Model comparison:** `scripts/compare_ai_models.py` found `gemini-3.5-flash-lite` passing all checks. `gemini-3.5-flash` hit the free-tier daily quota. `gemini-3.8-flash` returned 503 "high demand" for structured output, and its tool calls took about 104 s. OpenAI and Anthropic could not be compared because of billing.
- **Fixed during this validation:** billing errors (OpenAI 429 "no credits", Anthropic 400 "credit balance too low", Gemini quota) were reported as "bad request" or retried pointlessly. They now get a clear message, are not retried, and are fallback-eligible. Covered by regression tests.
- **`.env` placeholders:** values such as `your_openai_api_key_here` are treated as "no key" everywhere.

### Known limitations / not done
- **OpenAI and Anthropic:** not live-tested, so cross-provider live fallback is unverified. Needs `OPENAI_API_KEY` and `ANTHROPIC_API_KEY`.
- **`gemini-3.8-flash`:** intermittently 503/504 under provider load. Configure a fallback model.
- **Single process:** rate limiting and cancellation work per process (in-memory). Schedule duplicate protection is database-enforced and safe across workers.
- **DNS rebinding:** SSRF checks run at resolution time, so rebinding between the check and the connection is not fully mitigated (unchanged from Milestone 1).
- **Branches are sequential:** Merge is sequential synchronisation, not parallel execution.
- **Loops:** nested loops are not supported. Body node history keeps the last iteration plus the first 100 iteration summaries.
- **No cost figures:** pricing data is unverified, so no cost estimates are produced; token usage is provider-reported only.
- **Agent checkpointing:** none on disk. The state is serialisable, but durable pause/resume, human approval, wait and restart recovery remain Milestone 4.
- **Composio** and application integrations are Milestone 3.
- **UI not clicked through in a browser:** components are covered by vitest and a production build. Public form pages were served and submitted against the running servers.

### Manual configuration still needed
1. Replace the placeholders `OPENAI_API_KEY=your_openai_api_key_here` and `ANTHROPIC_API_KEY=your_anthropic_api_key_here` in `backend/.env` (placeholders are treated as no key). Then run `python scripts/compare_ai_models.py --providers openai anthropic` to pick a primary and fallback model per provider, and `python -m pytest -m live tests/test_ai_live.py -s`.
2. Production: set `APP_ENV=production`, `JWT_SECRET`, `CREDENTIALS_ENCRYPTION_KEY` and `PUBLIC_APP_URL`/`PUBLIC_BASE_URL`. Set `AI_ALLOW_PLATFORM_KEYS=true` only if platform keys should be shared.
3. Run `pip install -r backend/requirements.txt` for the new pinned LangChain, LangGraph, croniter and tzdata packages.

### Phase 0 details

### Phase 0 baseline (before any change, 2026-11-15)
- **Git:** branch `testing`, HEAD `ae9d0fc`, working tree clean.
- **Backend:** `python -m pytest -q` gave **163 passed, 2 skipped** (`live`). `ruff check` was clean.
- **Frontend:** `npm test` gave **26 passed** (the Milestone 1 notes said 25; the actual count was 26). `typecheck` OK. `lint` OK, with 1 pre-existing warning (Google Fonts `<link>` in `layout.tsx`).
- **Registry:** **33 types: 9 executable, 24 design-only, 0 partial.** The exact list is in `docs/NODE_CATALOGUE.md`.

### Phase 0 stabilization: Milestone 1 fix list (all six were still present; all now fixed)

| # | Item | Fix | Status |
|---|------|-----|--------|
| a | Predictable node ids and suggestions for invalid ids | Each registry definition has an `id_prefix`. The editor's `uniqueNodeId` returns the smallest free `<prefix>_<n>` (`set_1`, `http_1`). Previously it started at `nodes+1`, giving ids like `set_4`. The designer prompt uses the same convention. The planner and the runtime resolver add "Did you mean 'set_1'?" using `difflib`, or list the upstream nodes. | Implemented and tested |
| b | Data fields before the first run | New `infer_output` hook on `NodeDefinition` (`registry/output_hooks.py`), aggregated by `engine/output_fields.py`. Fields come from config for Set, Transform, Manual Trigger and End, from the schema for HTTP, Webhook and Filter, and are inherited for If and an End without output. Exposed as `POST /api/workflows/output-fields`. The data picker shows them as "expected" until a real run exists. Cycles and unknown or legacy operations are handled safely. | Implemented and tested |
| c | Set placeholder field and empty values | `core.set` now defaults to `fields: []`. `SetField` rejects blank names, `a..b` names, and empty values unless `type: string`. Planner messages from our validators are kept verbatim and readable. | Implemented and tested |
| d | Number-conversion errors | `coerce` produces messages like "Field 'amount' expects a number such as 42 or 3.5 …, but the value is the text 'twelve'", with a suggestion and details. Raw Python text is gone. NaN and Infinity are rejected. | Implemented and tested |
| e | Friendly Gemini errors | New `services/llm_errors.py` classifies errors as missing or invalid key, permission, quota, timeout, network, model not found, bad request, unavailable, empty or unknown. The REST path keeps Google's error body; API keys are scrubbed from all messages. A bad key or a network failure stops trying further models, and the SDK is skipped when it cannot help. `/api/workflows/generate` returns `{category, message, suggestion}`, and the UI shows the message plus the suggestion. | Implemented and tested; also checked live against Gemini (invalid key → `invalid_api_key`, no key leaked; real key → success) |
| f | Typed JSON editors | Backend typing was already correct, and is now covered by a regression test. New widgets: `json_template` (End output, HTTP body) and `keyvalue_json` (Transform mappings). They accept JSON with unquoted `{{refs}}` and store whole-reference strings, so numbers, objects and arrays keep their type. Invalid objects are reported, never saved as strings. | Implemented and tested |

### Phase 0 files
- **Backend, new:**
  - `app/registry/output_hooks.py`
  - `app/engine/output_fields.py`
  - `app/services/llm_errors.py`
  - `tests/test_output_fields.py` (15 tests)
  - `tests/test_m1_stabilization.py` (50 tests)
- **Backend, modified:**
  - `app/schemas/registry.py`: widgets, `id_prefix`, `infer_output`
  - `app/registry/executable_nodes.py`: hooks, prefixes, Set default, widgets
  - `app/registry/configs.py`: SetField validation
  - `app/registry/node_registry.py`: id prefixes in the designer catalogue
  - `app/engine/planner.py`: readable validator messages and id suggestions
  - `app/engine/expressions.py`: id suggestions
  - `app/executors/core.py`: conversion errors
  - `app/services/llm_service.py`: error classification and early stop
  - `app/services/workflow_reviewer.py`
  - `app/api/workflow.py`: structured errors
  - `app/api/workflows.py`: output-fields endpoint
- **Frontend, new:** `tests/stabilization.test.tsx` (14 tests).
- **Frontend, modified:**
  - `components/editor/fields.tsx`: JSON template parsing, `JsonTemplateEditor`, JSON-mode `KeyValueEditor`
  - `components/editor/NodeConfigPanel.tsx`: new widgets, inferred fields in the data picker
  - `lib/workflowMapping.ts`
  - `lib/api.ts`
  - `types/workflow.ts`
- **Docs:** `docs/NODE_CATALOGUE.md` (new), this file, and `docs/IMPLEMENTATION_PROGRESS.md`.

### Phase 0 test results (after the changes)
- **Backend:** `python -m pytest -q` gave **228 passed, 2 skipped** (the 2 `live` tests were not selected). `ruff check app tests alembic/env.py` was clean.
- **Frontend:**
  - `npm test`: **40 passed** (5 files).
  - `npm run typecheck`: OK.
  - `npm run lint`: OK; same single pre-existing warning.
  - `npm run build`: OK.
- **Live:** one Gemini designer call with the configured key succeeded, and one with a deliberately invalid key returned the classified error.

### Behaviour changes to be aware of
- A saved workflow whose Set node has an empty value (with a type other than `string`) now fails validation with a clear message. Before, it ran and produced `""`, or `False` for booleans. New Set nodes start with no fields.
- Set `number` fields reject `NaN` and `Infinity`.
- `/api/workflows/generate` error `detail` is now an object `{category, message, suggestion, status_code, model}` instead of a plain string. The frontend already reads `detail.message`.

## Milestone 1 — Core executable workflow engine: COMPLETE

### What works (verified)
- **Baseline.** `backup-phase2-phase3` was fast-forwarded into `testing`, which brings the Gemma reviewer, the Gemini primary/fallback chain and the design registry.
- **Canonical schema v2** (`backend/app/schemas/workflow.py`):
  - Each node has `operation`, `inputs`, `retry`, `timeout_seconds`, `on_error` and `ui.position`; each edge has `source_port`/`target_port`.
  - `start_nodes`/`end_nodes` are derived from the graph when omitted.
  - v1 documents still validate. The v1→v2 upgrader is `services/workflow_upgrade.py`; nodes bound to an external tool become `unsupported:<type>`.
- **Registry**: 9 executable operations plus 24 design-only types.

  | Operation | Notes |
  |---|---|
  | `core.manual_trigger` | Run payload becomes the trigger output |
  | `core.webhook_trigger` | Secret hashed token; method check; 1 MB body limit; sensitive headers dropped |
  | `core.set` | Typed fields; dotted paths create nested objects; optional keep-input |
  | `core.json_parse` | |
  | `core.filter` | Per-item `{{item.x}}` rules |
  | `core.transform` | Declarative mapping |
  | `core.if` | `true`/`false` ports; passes data through |
  | `core.end` | Sets the workflow output |
  | `http.request` | See below |

  `http.request` supports methods, query, headers, json/form/raw bodies, bearer/basic/header credentials, timeouts, a 5 MB response cap, per-hop SSRF checks on redirects, and categorised errors (401/403 → AUTH_FAILURE, 429 → RATE_LIMIT, 5xx → retryable PROVIDER_ERROR).
- **Engine**:
  - The planner checks unsupported/design-only operations, config models (extra keys rejected), graph topology, a single trigger, port validity, cycles, reachability, static references (must point upstream) and credential ownership.
  - The runner executes sequentially in topological order. Only edges whose port matches the source's route are active, so only the selected branch runs. Multiple active parents are combined as `{node_id: output}`.
  - Retries are bounded, with exponential backoff and jitter. Side-effecting requests (non-GET/HEAD/OPTIONS HTTP) are never auto-retried.
  - Node timeouts, a maximum execution duration, cancellation at node level, and `on_error: continue`.
  - Every state transition is persisted, including resolved inputs (redacted), outputs, errors, route, attempts, durations and logs.
  - On startup, interrupted runs are marked failed with "interrupted by restart".
- **Expressions**: `{{nodes.<id>.output...}}`, `{{trigger...}}`, `{{input...}}`, `{{item...}}` (Filter only), `{{execution.id}}`, `{{workflow.*}}`, and `| default(<json>)`. A whole-string expression keeps the native type. Errors are explicit: INVALID_MAPPING, or MISSING_INPUT with field, expression and suggestion. No `eval`.
- **Persistence and auth**:
  - SQLite with SQLAlchemy 2 async, plus an Alembic migration (`0001`) that is auto-applied on startup.
  - Tables: users, workflows, workflow_versions (internal snapshots: the current one plus those a run used; no user-visible versions since 2026-11-23), executions, node_executions, execution_logs, credentials (Fernet-encrypted).
  - Email/password authentication with Argon2 and JWT. Every resource is user-scoped; other users get 404.
- **API**:
  - `/api/auth/{register,login,me}`
  - `/api/workflows` CRUD, `/validate` (both unsaved and saved), `/{id}/run` (async, or `?wait=true`), `/{id}/executions`, `/{id}/webhook`
  - `/api/executions/{id}`, `/{id}/cancel`
  - `/api/webhooks/{id}/{token}`
  - `/api/credentials`
  - `/api/registry/*`, which now includes execution metadata, config JSON schema and UI field hints
  - `/api/workflows/generate`, which now requires login, runs off the event loop and returns v2 with `execution_readiness`
- **AI designer integration**:
  - The prompt contains the exact config example and output fields for each executable operation.
  - Config, port and mapping errors on executable nodes go back into the existing repair loop. Design-only nodes are allowed, and the generator falls back to the best structurally valid design.
- **Frontend** (Next.js, dark glass theme):
  - Login and register.
  - Workflow list with last-run status.
  - Editor: searchable node library, where design-only nodes are hidden by default and flagged.
  - Canvas: connect, delete and duplicate nodes; named If ports.
  - Config panel driven by the registry: expression inputs, conditions, set-fields, key/value, JSON, credential picker, webhook URL creation, retry/timeout/on-error settings, and a data picker built from real upstream outputs.
  - Save, Validate and Run (with a JSON payload dialog), and Cancel.
  - AI Designer drawer that loads into the same editor.
  - Credentials dialog.
  - Bottom panel: Execution (node list, plus input/output/error/log inspector with suggestion and correlation id), History, and Problems.
  - Node status comes only from polling the backend.
  - A generic same-origin proxy (`app/api/[...path]`) replaces the per-route proxies.

### Acceptance tests (all passing)
| # | Test | Evidence |
|---|---|---|
| 1 | Save and reload | `test_execution_api.py::test_manual_workflow_save_and_reload_with_versions` |
| 2–7, 10 | Real execution, data flow, Set, If branch, only branch runs, real HTTP | `test_demo_workflow_true_branch_runs_http_against_real_server`, `test_demo_workflow_false_branch_skips_http` (real local uvicorn server). Also checked live against `https://httpbin.org/post` |
| 8 | Invalid mappings | `test_missing_reference_fails_node_with_understandable_error`, `test_invalid_static_mapping_is_rejected_before_execution`, `test_engine_expressions.py` |
| 9 | Unsupported nodes rejected before run | `test_unsupported_nodes_are_rejected_before_execution`, `test_engine_planner.py` |
| 10 | History shows real I/O | `test_execution_history_lists_real_runs` |
| 11 | AI-designed workflow executes | `test_generated_workflow.py` (mock designer). **Live:** real Gemini produced a fully executable Manual → Set → If → HTTP → End design, which saved, validated and ran to completion (HTTP 200, false branch skipped) |

### Test results (exact, 2026-11-15)
**Backend**
- `python -m pytest -q`: **163 passed, 2 skipped**. The 2 skipped are `live` tests, which only run when selected with `-m live`.
- `ruff check app tests alembic/env.py`: all checks passed.

**Frontend**
- `npm test` (vitest): **25 passed**.
- `npm run typecheck`: OK.
- `npm run lint`: OK, with 1 pre-existing warning: the Google Fonts `<link>` in `layout.tsx`.
- `npm run build`: OK. A build run while `next dev` is running fails on a stale `.next` folder; delete `.next` first.

**Live runs against a real backend** (scratchpad scripts, not committed)
- The demo workflow ran against httpbin.org; both branches were verified.
- Gemini → save → run, as described under acceptance test 11.

**Not verified**
- Clicking through the UI in a real browser. The Chrome automation extension kept dropping its tab group. The UI is covered by component tests and a clean production build.

### Environment variables
- **Existing:** `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_FALLBACK_MODEL`, `GEMINI_REVIEWER_MODEL`, `MAX_GENERATION_RETRIES`, `MAX_REVIEW_CORRECTION_ATTEMPTS`, `ENABLE_WORKFLOW_REVIEW`, `MOCK_DEV_MODE`, `CORS_ORIGINS`.
- **New:**

  | Variable | Default / behaviour |
  |---|---|
  | `APP_ENV` | `development`. In production, `JWT_SECRET` and `CREDENTIALS_ENCRYPTION_KEY` are required |
  | `DATABASE_URL` | `sqlite+aiosqlite:///backend/agentic_flow.db` |
  | `DB_AUTO_MIGRATE` | `true` |
  | `JWT_SECRET` | Dev fallback with a warning in docs |
  | `JWT_EXPIRES_MINUTES` | `720` |
  | `CREDENTIALS_ENCRYPTION_KEY` | Fernet key. In dev it is derived from the JWT secret |
  | `HTTP_ALLOW_PRIVATE_NETWORKS` | `false` |
  | `HTTP_MAX_RESPONSE_BYTES` | |
  | `PUBLIC_BASE_URL` | Used to build webhook URLs |
  | `EXECUTION_MAX_DURATION_SECONDS` | `900` |
  | `WEBHOOK_MAX_BODY_BYTES` | |

- **Frontend:** `NEXT_PUBLIC_API_URL` makes the browser call the backend directly (needs CORS). When it is empty, `BACKEND_URL` is used by the server-side proxy.

### Known limitations / remaining issues
- **In-process runner.** A restart mid-run marks that run failed; resuming is Milestone 4. Serverless deployment cannot run background executions or keep SQLite.
- **Single process only.** Cancel signals reach only executions running in the same process.
- **Not implemented yet** (registered as design-only so the UI and planner flag them): Schedule trigger, app event triggers, merge/switch/loop/wait/parallel/join, and error routes.
- **SSRF.** Checks run at resolution time; DNS rebinding is not fully mitigated.
- **Auth.** JWTs live in `localStorage`. There is no refresh token and no login rate limiting.
- **Live designer behaviour.** Gemini latency with review enabled was 78–90 s per generation. The live designer can still pick wrong output paths that only fail at runtime (shown clearly as MISSING_INPUT).
- **ChatPanel.** Generating replaces the canvas contents; there is no merge.

### Next step
Milestone 2 (AI/Agent node), **once it is authorized**. Before coding it, verify current LangChain/LangGraph APIs and the provider model IDs.

## UI refresh: "Obsidian Glass" (2026-11-16, frontend only)
Visual-only overhaul. No changes to the backend, APIs, store, execution logic or component behaviour.
- **Design system** (`app/globals.css`, `tailwind.config.ts`, `app/layout.tsx`): obsidian palette (`#07080C`/`#0D0F17`), frosted `hud`/`glass` surfaces, gradient glowing `btn-primary`, emerald `btn-run`, `btn-icon`, `mono-badge`, `status-pill`, Inter + JetBrains Mono, thin scrollbars, fade/slide animations (respecting reduced motion).
- **Dashboard** (`app/workflows/page.tsx`): sticky glass nav with logo, avatar/email pill and sign-out icon; hero header and glowing CTA; workflow card grid with icon, version badge, relative time, pulsing semantic last-run badges, Active/webhook pills and a ghost trash button (same confirm + delete call).
- **Editor** (`components/editor/WorkflowEditor.tsx`): full-bleed dot-grid canvas with nebula glow; floating toolbar (back, editable title, iOS-style Active switch wrapping the original checkbox, segmented AI Designer/Credentials/Validate/Save, emerald Run); floating, collapsible left dock for Nodes / AI Designer; glass Controls and MiniMap (MiniMap hidden on small screens).
- **Node library / AI designer / config / execution panels / dialogs**: Lucide icons throughout, category-coloured icon tiles (`lib/icons.tsx`), search icon, Cursor-style prompt box with in-box Generate button, frosted suggestion cards, underline tabs, blurred modal backdrop.
- **Canvas nodes** (`components/CustomNode.tsx`): glass cards with glowing category accent and wash, icon badge, monospace id badge, status pill in the footer, glowing handles and edges.
- Category accents: Control flow is now blue (`#60a5fa`), Data teal (`#2dd4bf`), Knowledge sky (`#38bdf8`).
- Test change: `editorUnmount.test.tsx` finds the AI Designer button by title, because the `✦` glyph became an icon.
- Library items are still click-to-add (they were never draggable), so they use a pointer cursor, not a grab cursor.

## Key file map
| Concern | Location |
|---|---|
| Schema / upgrade | `backend/app/schemas/workflow.py`, `backend/app/services/workflow_upgrade.py` |
| Registry | `backend/app/registry/{node_registry,executable_nodes,configs,examples}.py` |
| Engine | `backend/app/engine/{contracts,expressions,conditions,planner,runner,worker,redaction}.py` |
| Executors | `backend/app/executors/{core,http}.py` |
| Persistence | `backend/app/db/`, `backend/alembic/`, `backend/app/services/{workflow_store,execution_store,credentials}.py` |
| API | `backend/app/api/` |
| Frontend editor | `frontend/components/editor/`, `frontend/store/editorStore.ts`, `frontend/lib/` |
| Tests | `backend/tests/`, `frontend/tests/` |

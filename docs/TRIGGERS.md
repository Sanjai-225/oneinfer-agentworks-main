# Triggers and flow nodes (Milestone 2)

## Workflow activation
- **Toolbar switch.** Every saved workflow has an **Active** switch in the editor toolbar (`PATCH /api/workflows/{id}/active`).
- **Inactive workflows** ignore webhook calls (409), and public form submissions (the form is offline, 404). Click and chat runs always work.
- **Defaults.** Existing workflows were migrated as active, so Milestone 1 webhooks keep working.

## Click Trigger (`core.manual_trigger`)
- The former Manual Trigger, relabelled (operation id unchanged, so saved workflows keep working).
- The node card and its config panel have a **Run workflow** button that starts a real backend run with the
  node's `sample_payload` (`{{trigger.<field>}}`). The toolbar Run dialog still allows a custom JSON payload.
- Duplicate starts are prevented: the store's `run` ignores calls while a run is starting or an execution is
  pending/running, and every run button is disabled in that state.

## Chat Trigger (`core.chat_trigger`)
- Config: `placeholder` (chat box hint) and `sample_message` (pre-fills the box).
- The node card, its config panel and the Run dialog provide a message box with **Send** (Enter sends,
  Shift+Enter adds a line). Sending calls `POST /api/workflows/{id}/run` with `{"input": {"message": "..."}}`
  (a bare string is also accepted).
- The run endpoint rejects an empty, non-string or over-long (32,000 characters) message with 422 **before**
  creating an execution; the executor re-checks it. Runs are recorded with `trigger_type=chat`.
- Output: `{"message": "...", "submitted_at": "<ISO time>"}`, so later nodes use `{{trigger.message}}`.

## Form Submission Trigger (`core.form_trigger`)
1. **Build the form.** Add the node and configure the title, description, fields, submit label and success message.
   - **Field types:** text, email, number, textarea, select, checkbox.
   - **Per-field options:** required, placeholder, options (select), min/max (number) and max length.
2. **Publish.** Save the workflow. The backend creates a public form id: `frm_` + 128 random bits, stable across saves.
3. **Share.** The node panel shows the public URL `{PUBLIC_APP_URL}/forms/{form_id}`, with *Copy*, *Open preview* and *New URL*. *New URL* rotates the id; the old one stops working at once.

### Public endpoint protections
| | Endpoint / behaviour |
|---|---|
| Definition | `GET /api/public/forms/{id}` returns only title, description, fields, submit label and the honeypot field name. Never the workflow, nodes, owner or config. |
| Submit | `POST /api/public/forms/{id}` with `{"data": {...}, "_hp": ""}`, JSON only (415 otherwise) |
| Body size | Capped by `FORM_MAX_BODY_BYTES` (413) |
| Rate limits | Per client IP (`FORM_RATE_LIMIT_PER_MINUTE`) and per form (×10) (429). In-memory per worker; see the limitations below. |
| Honeypot | A filled honeypot gets a normal success response but no run |
| Validation | On the server: types, required, email syntax, number range, select options, length, unknown fields → 422 with field errors |
| Unavailable | An unknown or rotated id, a disabled form, an inactive workflow or a removed node all return the same 404 |
| Not runnable | A workflow that fails validation returns 503 to the public; the owner sees the problems in the editor |

### Run output
- **Success.** The endpoint responds `202 {"ok": true, "message": <success message>}`. No execution ids or internal errors are returned.
- **Trigger output:**
  ```json
  {"submission": {"name": "Ada", "email": "ada@example.com", "budget": 5000, "consent": true},
   "submitted_at": "2026-11-15T12:00:00+00:00", "form_id": "frm_…"}
  ```
- **Typing.** The submission contains exactly the configured fields: numbers are numbers, checkboxes are booleans, empty optional fields are null.
- **Test runs from the editor** produce the same shape with `test_run: true`.

## Schedule Trigger: removed
- The Schedule Trigger (`core.schedule_trigger`), the scheduler loop, the `/schedules` and `/schedule-preview`
  endpoints and the `workflow_schedules` / `schedule_occurrences` tables (migration `0004`) were removed.
- A saved workflow that still contains the node keeps its definition, but the planner reports it as removed
  ("Replace it with a Click, Chat, Webhook or Form trigger") and it never runs.

## Switch, Merge, Loop Over Items
- **Switch** (`core.switch`):
  - Cases `{key, label, conditions}` use the same typed comparison rules as If/Else.
  - **Outputs:** one output port per case key, plus `default`. The editor and the planner derive the ports from the config in the same way (`DynamicPorts`).
  - **Routing:** `first` takes the first match; `all` takes every match.
  - **Trace:** the selected route and every case evaluation are recorded.
- **Merge** (`core.merge`):
  - **Inputs:** `input_1..input_N` (2–5). Every input must be connected.
  - **Modes:** `by_input` → `{input_1: …}`; `append` → `{items, count}`; `merge_objects` → one object.
  - **Requirement:** `require: all` fails with `MISSING_INPUT` when a connected branch did not run; `any` merges whatever arrived (use it after If/Switch).
  - **Semantics:** *sequential synchronisation*. The engine runs nodes one at a time in topological order, so Merge runs exactly once, after every predecessor has finished or been skipped. There is no parallel execution.
- **Loop Over Items** (`core.loop`):
  - **Ports:**
    - Nodes reachable from the `item` port form the **body**. The body runs once per element, with `{{item…}}` and `{{loop.index}}`, `{{loop.count}}`, `{{loop.is_first}}`, `{{loop.is_last}}` available.
    - After the last item, the `done` port continues with `{results, count, succeeded, failed, errors, items}`. `results[i]` is the output of the body's terminal node for item `i`.
  - **Bounds:** `max_items` (and `LOOP_MAX_ITEMS`) and `timeout_seconds`.
  - **Errors:** `on_item_error: stop|continue`.
  - **Body execution:** body nodes run through the normal node runner (retries, timeouts, persistence). Their history keeps the last iteration plus a per-iteration summary (first 100).
  - **Planner rules:**
    - body nodes cannot connect outside the body;
    - triggers, End nodes and nested loops are not allowed in a body;
    - nodes outside the loop cannot reference body nodes (use `…loop.output.results`);
    - `item`/`loop` are only valid inside a body.
- **Date & Time** (`core.datetime`) and **Array** (`core.array`): pure, bounded data operations. See the node descriptions in the editor.

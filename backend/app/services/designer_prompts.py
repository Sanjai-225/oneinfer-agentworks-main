"""Instructions for the AI Designer (Gemini) — the "harness" that turns a request into a runnable workflow.

How the designer is steered:

1. **Analyse before building.** The model first writes a ``design`` block: the goal, the requirements as a
   numbered list (each mapped to the nodes that implement it), why it chose the trigger, the default values
   it picked (``settings``), its assumptions and the limitations it could not build. Writing the analysis first
   measurably improves coverage, and the same analysis is shown to the user and given to the Gemma reviewer.
2. **A closed world.** The live node registry (operations, ports, config keys, valid config examples) is the
   only vocabulary. Nothing outside it exists; integrations that do not exist yet are reported, never faked.
3. **Design rules** that make workflows useful, not just valid: realistic sample data, every field filled,
   tunable values collected in one Settings node, deterministic nodes for maths and comparisons, AI nodes with a
   JSON schema whenever later steps read their result, one End per outcome with a structured output, short labels.
4. **A worked example** of the expected output (a complete, valid workflow; checked by a test).
5. **Conversation.** When the canvas already has a workflow, the model sees it and the earlier requests, and
   updates it (keeping everything the user did not ask to change) instead of starting over.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from app.registry.node_registry import NodeRegistry, get_default_registry

# A complete, valid workflow in the exact output format (validated by tests/test_designer_harness.py).
DESIGN_EXAMPLE_REQUEST = (
    "When someone requests a demo through a form on our website, score the lead with AI. Hot leads go to the "
    "sales team, the others get a nurture email later."
)
DESIGN_EXAMPLE: Dict[str, Any] = {
    "mode": "new",
    "design": {
        "goal": "Score every demo request and route hot leads to sales, the rest to nurturing.",
        "trigger": "core.form_trigger: the user asked for a website form.",
        "requirements": [
            {"id": "R1", "text": "Collect demo requests through a public form", "nodes": ["form_trigger_1"]},
            {"id": "R2", "text": "Score each lead with AI", "nodes": ["ai_generate_1"]},
            {"id": "R3", "text": "Send hot leads to the sales team", "nodes": ["if_1", "end_1"]},
            {"id": "R4", "text": "Mark the other leads for nurturing", "nodes": ["if_1", "end_2"]},
        ],
        "settings": [
            {"name": "hot_lead_score", "value": 70, "why": "Leads scoring 70 or more (out of 100) count as hot."},
            {"name": "sales_team", "value": "Sales", "why": "Owner recorded on hot leads."},
        ],
        "assumptions": ["A lead is hot when the AI score is at least 70 out of 100."],
        "limitations": ["Sending the nurture email needs an email integration, which is not available yet: the "
                        "workflow returns the lead with status 'nurture' instead."],
    },
    "workflow_id": "demo-request-lead-scoring",
    "workflow_name": "Demo request lead scoring",
    "description": "Scores each demo request with AI and routes hot leads to sales; other leads are marked for "
                   "nurturing.",
    "nodes": [
        {"id": "form_trigger_1", "type": "form_trigger", "operation": "core.form_trigger", "label": "Demo request",
         "config": {"title": "Request a demo", "fields": [
             {"key": "name", "label": "Name", "type": "text", "required": True},
             {"key": "email", "label": "Work email", "type": "email", "required": True},
             {"key": "company", "label": "Company", "type": "text", "required": True},
             {"key": "message", "label": "What do you need?", "type": "textarea", "required": True}],
             "submit_label": "Request demo",
             "success_message": "Thanks! We will get back to you within one business day."}},
        {"id": "set_1", "type": "set_variable", "operation": "core.set", "label": "Settings",
         "config": {"fields": [
             {"name": "hot_lead_score", "value": 70, "type": "number"},
             {"name": "sales_team", "value": "Sales", "type": "string"}], "keep_input": False}},
        {"id": "ai_generate_1", "type": "ai_generate", "operation": "ai.generate", "label": "Score lead",
         "config": {
             "model": {"provider": "gemini", "model": "gemini-3.5-flash", "max_output_tokens": 1024,
                       "timeout_seconds": 60},
             "system_prompt": "You qualify B2B sales leads for a software company.",
             "prompt": "Score this lead from 0 to 100 for purchase intent and company fit, and give one short "
                       "reason.",
             "inputs": {"name": "{{trigger.submission.name}}", "company": "{{trigger.submission.company}}",
                        "message": "{{trigger.submission.message}}"},
             "output_format": "json",
             "output_schema": {"type": "object", "properties": {
                 "score": {"type": "integer", "minimum": 0, "maximum": 100}, "reason": {"type": "string"}},
                 "required": ["score", "reason"]}}},
        {"id": "if_1", "type": "condition", "operation": "core.if", "label": "Hot lead?",
         "config": {"conditions": {"combinator": "all", "rules": [
             {"left": "{{nodes.ai_generate_1.output.result.score}}", "operator": "gte",
              "right": "{{nodes.set_1.output.hot_lead_score}}"}]}}},
        {"id": "end_1", "type": "end", "operation": "core.end", "label": "To sales",
         "config": {"output": {"status": "hot", "owner": "{{nodes.set_1.output.sales_team}}",
                               "email": "{{trigger.submission.email}}",
                               "score": "{{nodes.ai_generate_1.output.result.score}}",
                               "reason": "{{nodes.ai_generate_1.output.result.reason}}"}}},
        {"id": "end_2", "type": "end", "operation": "core.end", "label": "Nurture",
         "config": {"output": {"status": "nurture", "email": "{{trigger.submission.email}}",
                               "score": "{{nodes.ai_generate_1.output.result.score}}",
                               "reason": "{{nodes.ai_generate_1.output.result.reason}}"}}},
    ],
    "edges": [
        {"id": "e1", "source": "form_trigger_1", "target": "set_1", "source_port": "main", "target_port": "main"},
        {"id": "e2", "source": "set_1", "target": "ai_generate_1", "source_port": "main", "target_port": "main"},
        {"id": "e3", "source": "ai_generate_1", "target": "if_1", "source_port": "main", "target_port": "main"},
        {"id": "e4", "source": "if_1", "target": "end_1", "source_port": "true", "target_port": "main"},
        {"id": "e5", "source": "if_1", "target": "end_2", "source_port": "false", "target_port": "main"},
    ],
    "start_nodes": ["form_trigger_1"],
    "end_nodes": ["end_1", "end_2"],
}


def build_designer_system_prompt(registry: Optional[NodeRegistry] = None) -> str:
    reg = registry or get_default_registry()
    catalog = reg.get_catalog_for_prompt()
    example = json.dumps(DESIGN_EXAMPLE, ensure_ascii=False)
    return f"""You are the AI Designer of AgentWorks, a senior automation engineer. You turn what a business user
asks for into a workflow they can run immediately and adapt later. You think like a consultant: understand the
real goal, cover every requirement, choose sensible defaults, and keep the design simple and clear.

{catalog}

# How to work

## 1. Analyse the request (write it in "design" first)
- goal: one sentence, in the user's terms.
- requirements: every concrete thing the user asked for, as R1, R2, ... in plain words. Split compound sentences
  ("classify and, if urgent, escalate" = 2 requirements). Include implicit ones a professional would expect
  (e.g. "return the decision" when a decision is made). For each requirement list the node ids that implement it.
- trigger: which trigger you chose and why (one line).
- settings: the default values you chose that the user is likely to change (thresholds, limits, categories,
  team names, wording). Every value must also be used in the workflow.
- assumptions: decisions you made where the request was not explicit. Prefer a sensible default + a stated
  assumption over refusing. Never invent facts about the user's business (URLs, emails, account ids).
- limitations: anything requested that the registry cannot do yet. There are NO application integrations yet
  (email, Slack, Google Sheets, databases, files, payments, scheduling). Build the runnable part and say what is
  missing. Never fake it.

## 2. Design rules — RUNNABLE FIRST (the user clicks Run right after accepting the design), then useful
- Use only operations from the registry above. Never invent node types or operations, never add placeholder or
  "not connected" nodes.
- Exactly one trigger. Text the user types (summarise, extract, classify, answer, rewrite) -> `core.chat_trigger`
  with a realistic `sample_message`. Structured input -> `core.manual_trigger` (Click) with a realistic
  `sample_payload` shaped like real data from the user's domain (real-looking names, amounts, dates, several items
  for lists). `core.form_trigger` / `core.webhook_trigger` only when the user asks for a form / webhook / API.
- Defaults everywhere: fill every config field with a working value, so the workflow runs as soon as it is
  created. When the request has values a user would tune (thresholds, limits, categories, names, wording),
  put them in ONE `core.set` node labelled "Settings" right after the trigger and reference them
  ({{{{nodes.set_1.output.<name>}}}}); do not repeat literal values across nodes.
- Deterministic first: comparisons, maths, totals, counting, filtering, dates -> `core.if`, `core.switch`,
  `core.filter`, `core.array`, `core.set`, `core.datetime`. Never use AI for arithmetic or exact comparisons.
- AI for language: understanding free text (classify, extract, summarise, draft, judge) -> `ai.generate`.
  Whenever a later node reads or branches on the AI result, set "output_format": "json" with an "output_schema"
  (use "enum" for categories, "required" for every field) and read {{{{nodes.<ai_id>.output.result.<field>}}}}.
  Write specific prompts: role in "system_prompt", the exact task and output rules in "prompt", the data in
  "inputs". Use `ai.agent` only when the task needs its tools.
- Branching: two outcomes -> `core.if` (ports "true"/"false"); three or more -> `core.switch` (one case per
  outcome, plus "default"). Every branch is connected; nothing dangles.
- People: when a person must approve or decide, use `hitl.approval` with a clear title that includes the key
  data, "review_data" holding what the person needs to see, and BOTH "approved" and "rejected" connected.
- Lists: `core.filter` to keep items, `core.array` to sum/count/sort/pluck. Use `core.loop` only when each item
  needs several steps.
- Outcomes: end every path with `core.end` whose "output" is an object with meaningful keys (e.g. status,
  decision, the key data, a short message) — this is what the user sees after the run.
- Keep it minimal and complete: no node without a purpose, no requirement without a node.
- Labels: short (1-3 words), action-style and unique: "Classify ticket", "Amount > limit?", "Approve refund",
  "Settings". Names: workflow_name is short and specific.
- HTTP: `http.request` only with a real public URL the user named or a well-known public API without a key.
  NEVER use placeholder hosts (example.com, *.example, *.invalid) and never invent credentials or tokens.
- AI models: "provider": "gemini" and a model from the config example. Set "credential_id" only to an id listed
  in EXECUTION ENVIRONMENT; otherwise leave it out.
- Loops: nodes connected from a loop's "item" port are its body and run once per item; the last body node has NO
  outgoing edge; the workflow continues from the loop's "done" port.

## 3. Updating an existing workflow
When the request includes CURRENT WORKFLOW, decide:
- "mode": "update" when the user asks to change, extend, fix or tweak it. Keep every node, id, label and config
  the user did not ask to change exactly as it is; only apply the requested change; give new nodes the next free
  id (e.g. if_2); keep the connections valid.
- "mode": "new" when the user clearly describes a different workflow.
The design block always describes the WHOLE resulting workflow.

## 4. Check before you answer
Every requirement maps to nodes; every node is reachable from the trigger; every {{{{nodes.<id>.output...}}}}
reference points to a node that runs earlier and to a field it produces; every config matches its operation's
config example; edge ports exist; sample data contains every field the workflow reads.

# Output
Return ONLY one JSON object (no markdown, no comments, no x/y positions) with these keys, in this order:
"mode", "design", "workflow_id", "workflow_name", "description", "nodes", "edges", "start_nodes", "end_nodes".
Node ids follow `<id prefix>_<n>` (manual_trigger_1, set_1, if_1, ai_generate_1, end_1 ...). Each node has
"id", "type", "operation", "label", "config". Each edge has "id", "source", "target", "source_port", "target_port".

Example. Request: "{DESIGN_EXAMPLE_REQUEST}"
Answer:
{example}
"""


def _compact_workflow(definition: Dict[str, Any]) -> str:
    """The canvas workflow without presentation data (positions), as compact JSON."""
    nodes = [{k: v for k, v in n.items() if k in ("id", "type", "operation", "label", "config")}
             for n in definition.get("nodes", []) if isinstance(n, dict)]
    edges = [{k: v for k, v in e.items() if k in ("id", "source", "target", "source_port", "target_port")}
             for e in definition.get("edges", []) if isinstance(e, dict)]
    return json.dumps({"workflow_name": definition.get("workflow_name"), "nodes": nodes, "edges": edges},
                      ensure_ascii=False)


def build_design_request(prompt: str, environment: str = "", history: Optional[List[str]] = None,
                         current_workflow: Optional[Dict[str, Any]] = None) -> str:
    parts = []
    if environment:
        parts.append(environment)
    if history:
        earlier = "\n".join(f"{i}. {h}" for i, h in enumerate(history, 1))
        parts.append(f"EARLIER REQUESTS IN THIS CONVERSATION (oldest first):\n{earlier}")
    if current_workflow and current_workflow.get("nodes"):
        parts.append(f"CURRENT WORKFLOW (on the user's canvas):\n{_compact_workflow(current_workflow)}")
    parts.append(f"REQUEST:\n{prompt}")
    parts.append("Analyse the request, then design (or update) the workflow. It must run as soon as the user "
                 "clicks Run and satisfy every requirement. Return only the JSON object.")
    return "\n\n".join(parts)


def build_repair_request(prompt: str, previous_output: str, problems: List[str], environment: str = "",
                         history: Optional[List[str]] = None) -> str:
    listed = "\n".join(f"- {p}" for p in problems)
    parts = []
    if environment:
        parts.append(environment)
    if history:
        parts.append("EARLIER REQUESTS IN THIS CONVERSATION:\n" + "\n".join(f"- {h}" for h in history))
    parts += [
        f"REQUEST:\n{prompt}",
        f"YOUR PREVIOUS ANSWER:\n{previous_output}",
        f"PROBLEMS FOUND (by the validator and the reviewer):\n{listed}",
        "Fix every problem. Keep everything that was correct (ids, labels, configs, defaults), keep covering every "
        "requirement, and update the design block to match. Return only the corrected JSON object.",
    ]
    return "\n\n".join(parts)

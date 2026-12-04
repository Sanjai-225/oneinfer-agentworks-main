"""Mock workflow generator for local development and testing when GEMINI_API_KEY is unset.

NOTE: This is strictly a development/testing fallback. Every returned workflow is
clearly marked with '[MOCK DEV MODE]' in its name and description so it is never
confused with real LLM-generated output.

Every mock workflow is runnable as generated: it uses only internal executable
operations (Click/Chat triggers, data and logic nodes, Human Approval) with sample
input, and never calls placeholder endpoints or needs credentials. Steps that would
need an application integration (email, chat, payments) are not faked; the
description says what is out of scope until integrations exist.
"""

import re
import uuid
from typing import Any, Dict, List

from app.schemas.workflow import EdgeSchema, NodeSchema, WorkflowSchema

_MOCK = "[MOCK DEV MODE]"
_MOCK_NOTE = (
    "[MOCK DEV MODE - No GEMINI_API_KEY configured] Runnable template built only from internal nodes, with "
    "sample input. Application integrations (email, chat, payments) are not available yet, so no external "
    "service is called."
)


def _node(id_: str, type_: str, operation: str, label: str, note: str,
          config: Dict[str, Any]) -> NodeSchema:
    """``note`` documents the mock step for readers of this file; nodes carry no description."""
    return NodeSchema(id=id_, type=type_, operation=operation, label=label, config=config)


def _edge(id_: str, source: str, target: str, port: str = "main") -> EdgeSchema:
    return EdgeSchema(id=id_, source=source, target=target, source_port=port,
                      label=port if port in {"true", "false"} else None)


def _rule(left: str, operator: str, right: Any = None) -> Dict[str, Any]:
    rule: Dict[str, Any] = {"left": left, "operator": operator}
    if right is not None:
        rule["right"] = right
    return rule


def _if(id_: str, label: str, rules: List[Dict[str, Any]], combinator: str = "all") -> NodeSchema:
    return _node(id_, "condition", "core.if", label, "Routes to the true or false branch.",
                 {"conditions": {"combinator": combinator, "rules": rules}})


def _end(id_: str, label: str, output: Any) -> NodeSchema:
    return _node(id_, "end", "core.end", label, "Returns the final output.", {"output": output})


def _set(id_: str, label: str, fields: List[Dict[str, Any]]) -> NodeSchema:
    return _node(id_, "set_variable", "core.set", label, "Prepares named fields.",
                 {"fields": fields, "keep_input": False})


def _workflow(wf_id: str, name: str, summary: str, nodes: List[NodeSchema], edges: List[EdgeSchema]) -> WorkflowSchema:
    return WorkflowSchema(workflow_id=wf_id, workflow_name=f"{_MOCK} {name}", description=f"{_MOCK_NOTE} {summary}",
                          nodes=nodes, edges=edges)


def generate_mock_workflow(prompt: str) -> WorkflowSchema:
    """Generate a domain-appropriate, executable mock workflow for local testing."""
    prompt_lower = prompt.lower()
    wf_id = f"mock-{uuid.uuid4().hex[:8]}"

    if re.search(r"\b(http|fetch|endpoint|url|api request)\b", prompt_lower):
        return _executable_http_workflow(wf_id)
    if any(k in prompt_lower for k in ("invoice", "expense", "billing", "payment")):
        return _invoice_workflow(wf_id)
    if any(k in prompt_lower for k in ("support", "customer", "ticket", "order")):
        return _support_workflow(wf_id)
    if any(k in prompt_lower for k in ("email", "slack", "alert", "notification", "notify")):
        return _alert_workflow(wf_id)
    return _generic_workflow(wf_id, prompt)


def _click(sample: Dict[str, Any], label: str = "Run with sample data") -> NodeSchema:
    return _node("manual_trigger_1", "manual_trigger", "core.manual_trigger", label,
                 "Click Run to start the workflow with the sample payload.", {"sample_payload": sample})


def _chat(sample: str) -> NodeSchema:
    return _node("chat_trigger_1", "chat_trigger", "core.chat_trigger", "Chat Message",
                 "Type a message and send it to start the workflow.",
                 {"placeholder": "Type a message…", "sample_message": sample})


def _approval(id_: str, title: str, review_data: Any) -> NodeSchema:
    return _node(id_, "approval", "hitl.approval", "Approval", "Pauses the run until a person decides.",
                 {"title": title, "description": "Approve or reject this request.", "review_data": review_data,
                  "on_reject": "branch"})


def _invoice_workflow(wf_id: str) -> WorkflowSchema:
    return _workflow(
        wf_id, "Invoice Approval Routing",
        "Takes an invoice, asks a person to approve amounts above 5000 and auto-approves the rest. "
        "Paying the invoice needs a payment integration and is not part of this workflow.",
        [
            _click({"invoice_id": "INV-1042", "vendor": "Acme Supplies", "amount": 7250}),
            _set("set_1", "Normalize Invoice", [
                {"name": "vendor", "value": "{{trigger.vendor}}", "type": "string"},
                {"name": "amount", "value": "{{trigger.amount}}", "type": "number"},
                {"name": "invoice_id", "value": "{{trigger.invoice_id}}", "type": "string"},
            ]),
            _if("if_1", "Amount > 5000?", [_rule("{{nodes.set_1.output.amount}}", "gt", 5000)]),
            _approval("approval_1", "Approve invoice {{nodes.set_1.output.invoice_id}}?",
                      {"vendor": "{{nodes.set_1.output.vendor}}", "amount": "{{nodes.set_1.output.amount}}"}),
            _end("end_1", "Approved", {"invoice_id": "{{nodes.set_1.output.invoice_id}}", "status": "approved",
                                       "approved_by": "{{nodes.approval_1.output.decided_by}}"}),
            _end("end_2", "Rejected", {"invoice_id": "{{nodes.set_1.output.invoice_id}}", "status": "rejected",
                                       "reason": "{{nodes.approval_1.output.comment}}"}),
            _end("end_3", "Auto-approved", {"invoice_id": "{{nodes.set_1.output.invoice_id}}",
                                            "status": "auto_approved"}),
        ],
        [_edge("e1", "manual_trigger_1", "set_1"), _edge("e2", "set_1", "if_1"),
         _edge("e3", "if_1", "approval_1", "true"), _edge("e4", "approval_1", "end_1", "approved"),
         _edge("e5", "approval_1", "end_2", "rejected"), _edge("e6", "if_1", "end_3", "false")],
    )


def _support_workflow(wf_id: str) -> WorkflowSchema:
    return _workflow(
        wf_id, "Customer Support Triage",
        "Takes a support message from the chat box and flags urgent ones (urgent / refund) for escalation. "
        "Sending emails or chat notifications needs integrations and is not part of this workflow.",
        [
            _chat("Hi, I was charged twice for my order. This is urgent, I need a refund."),
            _set("set_1", "Read Message", [
                {"name": "message", "value": "{{trigger.message}}", "type": "string"},
            ]),
            _if("if_1", "Urgent?", [_rule("{{nodes.set_1.output.message}}", "contains", "urgent"),
                                    _rule("{{nodes.set_1.output.message}}", "contains", "refund")], "any"),
            _end("end_1", "Escalate", {"priority": "high", "escalate": True,
                                       "message": "{{nodes.set_1.output.message}}"}),
            _end("end_2", "Standard Queue", {"priority": "normal", "escalate": False,
                                             "message": "{{nodes.set_1.output.message}}"}),
        ],
        [_edge("e1", "chat_trigger_1", "set_1"), _edge("e2", "set_1", "if_1"),
         _edge("e3", "if_1", "end_1", "true"), _edge("e4", "if_1", "end_2", "false")],
    )


def _alert_workflow(wf_id: str) -> WorkflowSchema:
    return _workflow(
        wf_id, "Critical Alert Filter",
        "Takes a list of alert events and returns the critical ones. Posting them to Slack or email needs an "
        "integration and is not part of this workflow.",
        [
            _click({"alerts": [{"id": 1, "severity": "critical", "service": "api"},
                               {"id": 2, "severity": "warning", "service": "db"},
                               {"id": 3, "severity": "critical", "service": "auth"}]}),
            _node("filter_1", "filter", "core.filter", "Keep Critical Alerts", "Keeps alerts with severity 'critical'.",
                  {"items": "{{trigger.alerts}}",
                   "conditions": {"combinator": "all", "rules": [_rule("{{item.severity}}", "eq", "critical")]}}),
            _if("if_1", "Any Critical?", [_rule("{{nodes.filter_1.output.kept}}", "gt", 0)]),
            _end("end_1", "Critical Alerts", {"count": "{{nodes.filter_1.output.kept}}",
                                              "alerts": "{{nodes.filter_1.output.items}}"}),
            _end("end_2", "Nothing Critical", {"count": 0}),
        ],
        [_edge("e1", "manual_trigger_1", "filter_1"), _edge("e2", "filter_1", "if_1"),
         _edge("e3", "if_1", "end_1", "true"), _edge("e4", "if_1", "end_2", "false")],
    )


def _generic_workflow(wf_id: str, prompt: str) -> WorkflowSchema:
    return _workflow(
        wf_id, "Data Processing Pipeline",
        f"Generic template for: {prompt[:120]}",
        [
            _node("manual_trigger_1", "manual_trigger", "core.manual_trigger", "Start Manually",
                  "Run payload: {\"items\": [...], \"title\": string}.",
                  {"sample_payload": {"title": "Report", "items": [{"name": "a", "value": 1}]}}),
            _set("set_1", "Prepare Fields", [
                {"name": "title", "value": "{{trigger.title}}", "type": "string"},
                {"name": "items", "value": "{{trigger.items}}", "type": "array"},
            ]),
            _node("transform_1", "data_transform", "core.transform", "Build Result", "Maps the prepared fields.",
                  {"mappings": {"report.title": "{{nodes.set_1.output.title}}",
                                "report.items": "{{nodes.set_1.output.items}}"}}),
            _end("end_1", "Return Result", "{{nodes.transform_1.output.report}}"),
        ],
        [_edge("e1", "manual_trigger_1", "set_1"), _edge("e2", "set_1", "transform_1"),
         _edge("e3", "transform_1", "end_1")],
    )


def _executable_http_workflow(wf_id: str) -> WorkflowSchema:
    """Mock design that uses only executable registry operations (Manual -> Set -> If -> HTTP/End)."""
    return WorkflowSchema(
        workflow_id=wf_id,
        workflow_name="[MOCK DEV MODE] Conditional HTTP Fetch",
        description=(
            "[MOCK DEV MODE - No GEMINI_API_KEY configured] Reads an amount and URL from the run payload, "
            "fetches the URL when the amount exceeds 100, and returns the response."
        ),
        nodes=[
            NodeSchema(id="trigger_1", type="manual_trigger", operation="core.manual_trigger",
                       label="Start Manually",
                       config={"sample_payload": {"amount": 150, "url": "https://httpbin.org/get"}}),
            NodeSchema(id="set_1", type="set_variable", operation="core.set", label="Prepare Request",
                       config={"fields": [
                           {"name": "amount", "value": "{{trigger.amount}}", "type": "number"},
                           {"name": "target_url", "value": "{{trigger.url}}", "type": "string"},
                       ], "keep_input": False}),
            NodeSchema(id="if_1", type="condition", operation="core.if", label="Amount Above 100?",
                       config={"conditions": {"combinator": "all", "rules": [
                           {"left": "{{nodes.set_1.output.amount}}", "operator": "gt", "right": 100}]}}),
            NodeSchema(id="http_1", type="api_call", operation="http.request", label="Fetch URL",
                       config={"method": "GET", "url": "{{nodes.set_1.output.target_url}}", "timeout_seconds": 15}),
            NodeSchema(id="end_fetched", type="end", operation="core.end", label="Return Response",
                       config={"output": {"status": "{{nodes.http_1.output.status_code}}",
                                          "body": "{{nodes.http_1.output.body}}"}}),
            NodeSchema(id="end_skipped", type="end", operation="core.end", label="Skip Small Amounts",
                       config={"output": {"skipped": True, "amount": "{{nodes.set_1.output.amount}}"}}),
        ],
        edges=[
            EdgeSchema(id="e1", source="trigger_1", target="set_1"),
            EdgeSchema(id="e2", source="set_1", target="if_1"),
            EdgeSchema(id="e3", source="if_1", target="http_1", source_port="true", label="true"),
            EdgeSchema(id="e4", source="http_1", target="end_fetched"),
            EdgeSchema(id="e5", source="if_1", target="end_skipped", source_port="false", label="false"),
        ],
        start_nodes=["trigger_1"],
        end_nodes=["end_fetched", "end_skipped"],
    )

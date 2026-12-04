"""Removed (legacy) node types: identification data only.

Milestone 2 removed every design-only node type from the active registry, and the
Schedule Trigger was later removed from the product.
Workflows saved earlier may still contain them. This module lets the planner,
the API and the editor *identify* such nodes and explain what to do. It never
maps a legacy node to an executable operation: legacy nodes keep their
original type/operation, config and connections and are always rejected
before execution.
"""

from __future__ import annotations

from typing import Dict, Optional

from pydantic import BaseModel

UNSUPPORTED_PREFIX = "unsupported:"  # re-exported by app.services.workflow_upgrade


class LegacyNodeType(BaseModel):
    node_type: str
    label: str
    category: str
    description: str
    reason: str
    replacement: Optional[str] = None  # human advice, never applied automatically


def _l(node_type: str, label: str, category: str, description: str, reason: str,
       replacement: Optional[str] = None) -> LegacyNodeType:
    return LegacyNodeType(node_type=node_type, label=label, category=category, description=description,
                          reason=reason, replacement=replacement)


_INTEGRATION = "Application integrations are not available yet (planned with the Composio integration)."
_TRIGGER_REPLACEMENT = "Replace it with a Click, Chat, Webhook or Form trigger."

LEGACY_NODE_TYPES: Dict[str, LegacyNodeType] = {n.node_type: n for n in [
    _l("schedule_trigger", "Schedule Trigger (legacy)", "triggers",
       "Fires periodically based on a cron expression or interval.",
       "Scheduled triggers are no longer supported.", _TRIGGER_REPLACEMENT),
    # The executable Schedule Trigger (Milestone 2) was removed from the product; workflows that still
    # use it (operation `core.schedule_trigger`, type `schedule`) are reported, never remapped.
    _l("core.schedule_trigger", "Schedule Trigger (removed)", "triggers",
       "Started the workflow on a recurring schedule.",
       "Scheduled triggers are no longer supported.", _TRIGGER_REPLACEMENT),
    _l("email_trigger", "Inbound Email Trigger", "triggers",
       "Listens for incoming emails matching filters.", _INTEGRATION,
       "Use a Webhook Trigger or Form Trigger for now."),
    _l("webhook_output", "HTTP / Webhook Response", "triggers",
       "Returns an HTTP response to the caller or dispatches an outbound webhook.",
       "Synchronous webhook responses are not supported.",
       "To call another system use HTTP Request; to finish a path use End."),
    _l("email_output", "Send Email", "triggers", "Composes and sends an email.", _INTEGRATION,
       "Use HTTP Request against your email provider's API."),
    _l("notification_output", "Push Notification / Alert", "triggers",
       "Broadcasts alerts to Slack, Discord or SMS.", _INTEGRATION,
       "Use HTTP Request against the service's webhook URL."),
    _l("llm_agent", "AI Agent / LLM Reasoning (legacy)", "ai",
       "Generative reasoning and instruction following.", "The legacy design-only AI node never executed.",
       "Replace it with the AI Agent (ai.agent) or AI Generate (ai.generate)."),
    _l("text_classifier", "Intent & Category Classifier (legacy)", "ai",
       "Categorizes text into predefined classes.", "The legacy design-only AI node never executed.",
       "Replace it with AI Generate (ai.generate) and an output schema with an enum."),
    _l("entity_extractor", "Entity & Data Extractor (legacy)", "ai",
       "Extracts structured entities from text.", "The legacy design-only AI node never executed.",
       "Replace it with AI Generate (ai.generate) and a structured output schema."),
    _l("summarizer", "Document & Text Summarizer (legacy)", "ai",
       "Summarizes long text.", "The legacy design-only AI node never executed.",
       "Replace it with AI Generate (ai.generate)."),
    _l("database_query", "Database Query (Read)", "tools_utilities", "Queries database tables.",
       "No database connector exists.", "Query your database's HTTP API with HTTP Request."),
    _l("database_update", "Database Write / Mutate", "tools_utilities", "Writes records to a database.",
       "No database connector exists.", "Call your database's HTTP API with HTTP Request."),
    _l("file_operation", "File & Document Storage", "tools_utilities", "Reads or writes files.",
       "No storage connector exists.", None),
    _l("tool_integration", "External Service Tool", "tools_utilities", "Invokes third-party SaaS actions.",
       _INTEGRATION, "Use HTTP Request against the service's API."),
    _l("switch", "Multi-Way Switch / Router (legacy)", "logic_flow", "Routes execution to one of several paths.",
       "The legacy design-only switch never executed.", "Replace it with the executable Switch (core.switch)."),
    _l("loop", "Loop / For-Each Iterator (legacy)", "logic_flow", "Iterates over an array of items.",
       "The legacy design-only loop never executed.",
       "Replace it with the executable Loop Over Items (core.loop)."),
    _l("error_handler", "Error / Exception Handler", "logic_flow", "Catches failures in upstream nodes.",
       "Error routes are not supported.", "Set the failing node's 'On error' setting to 'Continue'."),
    _l("code_execution", "Custom Script Execution", "data_operations", "Runs a custom script.",
       "The legacy design-only script node never executed.",
       "Replace it with the Code node (core.code), which runs your Python in an isolated sandbox, or "
       "use Set, Transform, Filter, Date & Time or Array operations."),
    _l("vector_search", "Vector Semantic Search", "integrations", "Vector similarity search.",
       "No vector store exists.", None),
    _l("knowledge_retrieval", "Knowledge Base Lookup", "integrations", "Looks up knowledge bases.",
       "No knowledge store exists.", "Query your knowledge base's HTTP API with HTTP Request."),
    _l("merge", "Merge (legacy)", "data_operations", "Combines data from several branches.",
       "The legacy design-only merge never executed.", "Replace it with the executable Merge (core.merge)."),
    _l("wait", "Wait (legacy)", "logic_flow", "Pauses execution for a duration or event.",
       "The legacy design-only wait never executed.", "Replace it with the executable Wait (core.wait)."),
    _l("parallel_branch", "Parallel Branch", "logic_flow", "Runs branches concurrently.",
       "The engine executes branches sequentially; parallel branches are not supported.",
       "Connect several nodes to the same output; they run one after another."),
    _l("join", "Join", "logic_flow", "Waits for parallel branches.",
       "The engine executes branches sequentially; joins are not supported.",
       "Use the executable Merge (core.merge) to combine branch outputs."),
]}


def legacy_type_of(operation: Optional[str], node_type: Optional[str] = None) -> Optional[str]:
    """The removed node type a canonical node refers to, if any."""
    candidates = []
    if operation:
        candidates.append(operation[len(UNSUPPORTED_PREFIX):] if operation.startswith(UNSUPPORTED_PREFIX)
                          else operation)
    if node_type:
        candidates.append(node_type)
    for c in candidates:
        if c and c.strip().lower() in LEGACY_NODE_TYPES:
            return c.strip().lower()
    return None


def legacy_message(node_label: str, legacy_type: str) -> tuple[str, str]:
    """(message, suggestion) explaining a removed node type and how to proceed."""
    info = LEGACY_NODE_TYPES[legacy_type]
    message = (f"Node {node_label} uses '{info.label}' ({legacy_type}), a node type that was removed from the "
               f"library. {info.reason}")
    suggestion = (f"{info.replacement + ' ' if info.replacement else ''}Its original configuration and "
                  "connections are preserved; edit or replace the node, or delete it, to run this workflow.")
    return message, suggestion

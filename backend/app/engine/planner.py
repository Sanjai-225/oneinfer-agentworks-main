"""Pre-execution planner: validates a canonical workflow and computes the run order.

Used by ``POST /api/workflows/validate``, ``POST /api/workflows/{id}/validate``, the editor's live validation,
the AI designer and before every execution. A workflow with any ``error`` issue never starts; ``warning``
issues are shown but do not block.

Validation runs in this order (each issue carries a stable ``code``):

1. Limits            ``limits.*``      node/edge counts, config size
2. Nodes             ``node.*``        operation known, executable, not legacy
   Config            ``config.*``      node config against its operation's config model (field-level messages)
3. Connections       ``graph.*``       self-loops, duplicates, exactly one trigger, ports, unconnected inputs
4. Structure         ``graph.*``       cycles (with the connection that closes them), reachability
   Loop bodies       ``loop.*``        what may run once per item
5. References        ``ref.*``         ``{{...}}`` syntax, scope (item/loop), node exists and runs earlier,
                                       field produced by the source node (warning)
6. Credentials       ``cred.*``        present, owned by the user, of the right type; AI provider keys

Every problem is collected (validation never stops at the first one), de-duplicated and sorted: errors first,
then by the node's position in the workflow.
"""

from __future__ import annotations

import difflib
import heapq
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable, Collection, Dict, Iterable, List, Mapping, Optional, Set, Tuple

from pydantic import ValidationError

from app.core.errors import ErrorCategory, NodeExecutionError, ValidationIssue
from app.engine.expressions import ParsedExpression, iter_expressions, parse_expression, unknown_node_suggestion
from app.executors import get_executor
from app.registry.legacy import legacy_message, legacy_type_of
from app.registry.node_registry import NodeRegistry, get_default_registry
from app.registry.output_hooks import path_segment
from app.schemas.registry import NodeDefinition
from app.schemas.workflow import CANONICAL_SCHEMA_VERSION, EdgeSchema, NodeSchema, WorkflowSchema
from app.services.workflow_upgrade import UNSUPPORTED_PREFIX
from app.validators.config_errors import describe_config_errors

MAX_NODES = 250
MAX_EDGES = 1000
MAX_NODE_CONFIG_BYTES = 256 * 1024

# Sources whose inferred output fields are exact enough to check {{...}} field paths against. A Click Trigger's
# sample payload is only an example (the real run payload may differ), so its fields are never enforced.
_FIELD_CHECK_SOURCES = {"config", "schema"}
_FIELD_CHECK_SKIP_OPS = {"core.manual_trigger"}


@dataclass
class ExecutionPlan:
    valid: bool
    issues: List[ValidationIssue] = field(default_factory=list)
    order: List[str] = field(default_factory=list)
    trigger_node_id: Optional[str] = None
    ancestors: Dict[str, Set[str]] = field(default_factory=dict)
    incoming: Dict[str, List[EdgeSchema]] = field(default_factory=dict)
    outgoing: Dict[str, List[EdgeSchema]] = field(default_factory=dict)
    definitions: Dict[str, NodeDefinition] = field(default_factory=dict)
    # Loop Over Items: loop node id -> body node ids (topological order); body node id -> owning loop id.
    loop_bodies: Dict[str, List[str]] = field(default_factory=dict)
    body_owner: Dict[str, str] = field(default_factory=dict)

    @property
    def errors(self) -> List[ValidationIssue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> List[ValidationIssue]:
        return [i for i in self.issues if i.severity == "warning"]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "valid": self.valid,
            "issues": [i.model_dump(mode="json") for i in self.issues],
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
            "order": self.order,
            "trigger_node_id": self.trigger_node_id,
        }


def _find_credential_ids(value: Any, path: str = "") -> Iterable[tuple[str, Any]]:
    if isinstance(value, dict):
        for k, v in value.items():
            sub = f"{path}.{k}" if path else k
            if k == "credential_id":
                yield sub, v
            else:
                yield from _find_credential_ids(v, sub)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _find_credential_ids(v, f"{path}[{i}]")


PLACEHOLDER_HOSTS = ("example.com", "example.org", "example.net")
PLACEHOLDER_TLDS = ("invalid", "example", "localhost.example")
_HTTP_AUTH_CREDENTIAL = {"bearer": "http_bearer", "basic": "http_basic", "header": "http_header"}


def placeholder_host(url: Any) -> Optional[str]:
    """The host of a static URL that is a documentation placeholder (example.com, *.invalid ...), else None."""
    if not isinstance(url, str) or "{{" in url:
        return None
    from urllib.parse import urlparse

    try:
        host = (urlparse(url.strip()).hostname or "").lower()
    except ValueError:
        return None
    if not host:
        return None
    if any(host == h or host.endswith("." + h) for h in PLACEHOLDER_HOSTS) or host.rsplit(".", 1)[-1] in PLACEHOLDER_TLDS:
        return host
    return None


def ai_platform_key_usable(provider: str) -> bool:
    """True when AI nodes for ``provider`` may run without a user credential (server key configured and allowed)."""
    from app.ai.catalog import platform_key
    from app.core.config import get_settings

    return bool(platform_key(provider)) and get_settings().AI_ALLOW_PLATFORM_KEYS


def _check_ai_keys(node: NodeSchema, types: Optional[Mapping[str, str]], add: Callable[..., None]) -> None:
    """AI nodes need a usable provider key: a matching user credential, or an allowed platform key."""
    from app.ai.catalog import PROVIDERS

    config = node.config if isinstance(node.config, dict) else {}
    for key in ("model", "fallback_model"):
        target = config.get(key)
        if not isinstance(target, dict):
            continue
        info = PROVIDERS.get(str(target.get("provider") or "").strip().lower())
        if info is None:
            continue  # unsupported/removed providers are reported by config validation
        cred = target.get("credential_id")
        if cred:
            if types is not None and cred in types and types[cred] != info.credential_type:
                add(ErrorCategory.MISSING_CREDENTIALS, "cred.wrong_type",
                    f"The selected credential is not a {info.label} API key.",
                    node_id=node.id, field_=f"{key}.credential_id",
                    suggestion=f"Select a '{info.label} API key' credential in the model settings.")
        elif not ai_platform_key_usable(info.id):
            add(ErrorCategory.MISSING_CREDENTIALS, "ai.no_key",
                f"No {info.label} API key is configured for this node.",
                node_id=node.id, field_=f"{key}.credential_id",
                suggestion=f"Add a '{info.label} API key' under Credentials, then select it in this node's "
                           "model settings.")


# --------------------------------------------------------------------------------------------- references
def _segments_path(segments: Iterable[Any]) -> str:
    """Expression segments as an output path (``.a.b[0]``); indexes are normalised to ``[0]``."""
    out = ""
    for seg in segments:
        out += "[0]" if isinstance(seg, int) else path_segment(str(seg))
    return out


_INDEX = re.compile(r"\[\d+\]")


def _is_child(child: str, parent: str) -> bool:
    return child.startswith(parent) and len(child) > len(parent) and child[len(parent)] in ".["


def path_is_known(path: str, known: Collection[str]) -> bool:
    """Whether ``path`` can exist given a node's known output paths.

    Known when it is one of them, a parent of one (``.a`` when ``.a.b`` is known), or below a known *leaf*
    whose content is not described (``.body.items`` when only ``.body`` is known).
    """
    if not path:
        return True
    p = _INDEX.sub("[0]", path)
    ks = {_INDEX.sub("[0]", k) for k in known}
    if p in ks or any(_is_child(k, p) for k in ks):
        return True
    return any(_is_child(p, k) and not any(_is_child(o, k) for o in ks) for k in ks)


def _display_path(path: str) -> str:
    return path[1:] if path.startswith(".") else path


def _closest_path(path: str, known: Collection[str]) -> Optional[str]:
    pool = sorted({_display_path(k) for k in known})
    match = difflib.get_close_matches(_display_path(_INDEX.sub("[0]", path)), pool, n=1, cutoff=0.6)
    return match[0] if match else None


# ------------------------------------------------------------------------------------------------ cycles
def _cycle_components(nodes: List[str], succ: Mapping[str, List[str]]) -> List[List[str]]:
    """Strongly connected components with more than one node (Tarjan, iterative)."""
    index: Dict[str, int] = {}
    low: Dict[str, int] = {}
    on_stack: Set[str] = set()
    stack: List[str] = []
    components: List[List[str]] = []
    counter = 0
    for root in nodes:
        if root in index:
            continue
        work = [(root, iter(succ.get(root, [])))]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            v, it = work[-1]
            advanced = False
            for w in it:
                if w not in index:
                    index[w] = low[w] = counter
                    counter += 1
                    stack.append(w)
                    on_stack.add(w)
                    work.append((w, iter(succ.get(w, []))))
                    advanced = True
                    break
                if w in on_stack:
                    low[v] = min(low[v], index[w])
            if advanced:
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[v])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                if len(comp) > 1:
                    components.append(comp)
    return components


def _closing_edge(component: List[str], edges: List[EdgeSchema], order_index: Mapping[str, int]
                  ) -> Tuple[Optional[EdgeSchema], List[str]]:
    """A connection that closes a loop inside ``component`` and the loop path (DFS back edge)."""
    members = set(component)
    out: Dict[str, List[EdgeSchema]] = defaultdict(list)
    for e in edges:
        if e.source in members and e.target in members:
            out[e.source].append(e)
    start = min(component, key=lambda n: order_index.get(n, 0))
    path: List[str] = []
    on_path: Set[str] = set()
    visited: Set[str] = set()

    def dfs(n: str) -> Optional[EdgeSchema]:
        path.append(n)
        on_path.add(n)
        visited.add(n)
        for e in out.get(n, []):
            if e.target in on_path:
                return e
            if e.target not in visited:
                found = dfs(e.target)
                if found is not None:
                    return found
        path.pop()
        on_path.discard(n)
        return None

    back = dfs(start)
    if back is None:
        return None, component
    loop = path[path.index(back.target):] + [back.target]
    return back, loop


# ---------------------------------------------------------------------------------------------- planner
def plan_workflow(
    workflow: WorkflowSchema,
    registry: Optional[NodeRegistry] = None,
    credential_ids: Optional[Collection[str] | Mapping[str, str]] = None,
) -> ExecutionPlan:
    """Validate ``workflow`` and compute its execution plan.

    ``credential_ids`` is the executing user's credentials (``{id: type}`` or a collection of ids). When given,
    credential ownership, credential types and AI provider keys are checked too; ``None`` skips user checks
    (structural validation only).
    """
    reg = registry or get_default_registry()
    issues: List[ValidationIssue] = []

    def add(category: ErrorCategory, code: str, message: str, *, node_id: Optional[str] = None,
            edge_id: Optional[str] = None, field_: Optional[str] = None, severity: str = "error",
            suggestion: Optional[str] = None, field_label: Optional[str] = None) -> None:
        issue = ValidationIssue(category=category, code=code, message=message, node_id=node_id, edge_id=edge_id,
                                field=field_ or None, field_label=field_label, severity=severity,
                                suggestion=suggestion)
        # A field-level config problem is shown right under its field; a generic "fix this field" hint would only
        # repeat the message, so those keep a suggestion only when there is a concrete one.
        issues.append(issue if code.startswith("config.") and field_ else issue.with_defaults())

    if workflow.schema_version < CANONICAL_SCHEMA_VERSION:
        add(ErrorCategory.SCHEMA_VALIDATION, "schema.outdated",
            "This workflow uses an old format and must be converted before it can run.",
            suggestion="Open and save the workflow in the editor; it is converted automatically.")

    node_ids = [n.id for n in workflow.nodes]
    index = {nid: i for i, nid in enumerate(node_ids)}
    node_by_id = {n.id: n for n in workflow.nodes}
    label_of = {n.id: n.label for n in workflow.nodes}
    definitions: Dict[str, NodeDefinition] = {}

    # ------------------------------------------------------------------ 1. limits
    if len(node_ids) > MAX_NODES:
        add(ErrorCategory.SCHEMA_VALIDATION, "limits.too_many_nodes",
            f"The workflow has {len(node_ids)} nodes; the limit is {MAX_NODES}.",
            suggestion="Split it into smaller workflows.")
    if len(workflow.edges) > MAX_EDGES:
        add(ErrorCategory.SCHEMA_VALIDATION, "limits.too_many_edges",
            f"The workflow has {len(workflow.edges)} connections; the limit is {MAX_EDGES}.",
            suggestion="Split it into smaller workflows.")
    for node in workflow.nodes:
        try:
            size = len(json.dumps(node.config, default=str))
        except (TypeError, ValueError):
            size = 0
        if size > MAX_NODE_CONFIG_BYTES:
            add(ErrorCategory.SCHEMA_VALIDATION, "limits.config_too_large",
                f"The configuration is {size // 1024} KB; the limit is {MAX_NODE_CONFIG_BYTES // 1024} KB.",
                node_id=node.id, suggestion="Move large data out of the node (e.g. load it with an HTTP Request).")

    # ------------------------------------------------------------------ 2. nodes and their config
    for node in workflow.nodes:
        op = node.operation
        label = f"'{node.label}'"
        if not op:
            add(ErrorCategory.UNSUPPORTED_CAPABILITY, "node.no_operation", f"Node {label} has no operation.",
                node_id=node.id, suggestion="Delete it and add a node from the node library.")
            continue
        legacy = legacy_type_of(op, node.type)
        definition = None if op.startswith(UNSUPPORTED_PREFIX) else reg.get_operation(op)
        if definition is None and legacy:
            # A node type removed from the library (Milestone 2). Kept as-is, never remapped.
            message, suggestion = legacy_message(f"{label} ({node.id})", legacy)
            add(ErrorCategory.UNSUPPORTED_CAPABILITY, "node.legacy", message, node_id=node.id, suggestion=suggestion)
            continue
        if op.startswith(UNSUPPORTED_PREFIX):
            old_type = op[len(UNSUPPORTED_PREFIX):]
            successor = reg.get(old_type)
            replace_with = (f"Replace it with '{successor.label}' ({successor.operation_id})"
                            if successor is not None and successor.executable
                            else "Replace it with an operation from the node library")
            add(ErrorCategory.UNSUPPORTED_CAPABILITY, "node.unsupported",
                f"Node {label} uses type '{old_type}', which has no executable implementation.",
                node_id=node.id,
                suggestion=f"{replace_with}; its stored configuration and connections are kept so you can copy "
                           "what you need.")
            continue
        if definition is None:
            add(ErrorCategory.UNSUPPORTED_CAPABILITY, "node.unknown_operation",
                f"Node {label} uses unknown operation '{op}'.", node_id=node.id,
                suggestion="Replace it with an operation from the node library.")
            continue
        definitions[node.id] = definition
        if not definition.executable or get_executor(op) is None:
            add(ErrorCategory.UNSUPPORTED_CAPABILITY, "node.not_executable",
                f"Node {label} ('{definition.label}') is design-only and cannot execute yet.", node_id=node.id)
            continue
        if definition.config_model is not None:
            try:
                definition.config_model.model_validate(node.config)
            except ValidationError as exc:
                for problem in describe_config_errors(definition, exc):
                    add(ErrorCategory.SCHEMA_VALIDATION, problem.code, problem.message, node_id=node.id,
                        field_=problem.field, field_label=problem.label, suggestion=problem.suggestion)

    # ------------------------------------------------------------------ 3. connections
    incoming: Dict[str, List[EdgeSchema]] = defaultdict(list)
    outgoing: Dict[str, List[EdgeSchema]] = defaultdict(list)
    seen_edges: Dict[Tuple[str, str, str, str], str] = {}
    graph_edges: List[EdgeSchema] = []  # without self-loops and duplicates (reported once, never re-reported)
    for edge in workflow.edges:
        if edge.source == edge.target:
            add(ErrorCategory.GRAPH_VALIDATION, "graph.self_loop",
                f"'{label_of.get(edge.source, edge.source)}' is connected to itself.",
                node_id=edge.source, edge_id=edge.id, suggestion="Delete this connection.")
            continue
        key = (edge.source, edge.source_port, edge.target, edge.target_port)
        if key in seen_edges:
            add(ErrorCategory.GRAPH_VALIDATION, "graph.duplicate_edge",
                f"'{label_of.get(edge.source)}' → '{label_of.get(edge.target)}' is connected twice "
                f"(same as '{seen_edges[key]}').", node_id=edge.target, edge_id=edge.id,
                suggestion="Delete the duplicate connection; it would run the next node twice.")
            continue
        seen_edges[key] = edge.id
        graph_edges.append(edge)
        incoming[edge.target].append(edge)
        outgoing[edge.source].append(edge)

    triggers = [nid for nid, d in definitions.items() if d.is_trigger]
    trigger_id: Optional[str] = None
    if not triggers:
        add(ErrorCategory.GRAPH_VALIDATION, "graph.no_trigger", "The workflow has no trigger node.",
            suggestion="Add a Click, Chat, Webhook or Form trigger as the first node.")
    else:
        trigger_id = triggers[0]
        for nid in triggers[1:]:
            add(ErrorCategory.GRAPH_VALIDATION, "graph.multiple_triggers",
                f"Only one trigger node is supported per workflow; '{label_of[trigger_id]}' is already the "
                "trigger.", node_id=nid, suggestion="Delete this trigger, or move the steps to another workflow.")
    for nid in triggers:
        for edge in incoming.get(nid, []):
            add(ErrorCategory.GRAPH_VALIDATION, "graph.trigger_has_input",
                "Trigger nodes cannot have incoming connections; a trigger always starts the workflow.",
                node_id=nid, edge_id=edge.id, suggestion="Delete the connection into the trigger.")

    ports: Dict[str, tuple[List[str], List[str]]] = {
        nid: d.ports_for(node_by_id[nid].config) for nid, d in definitions.items()}
    for edge in graph_edges:
        src, tgt = definitions.get(edge.source), definitions.get(edge.target)
        src_out = ports[edge.source][1] if src is not None else []
        tgt_in = ports[edge.target][0] if tgt is not None else []
        if src is not None and edge.source_port not in src_out:
            allowed = ", ".join(src_out) or "none (it ends the path)"
            close = difflib.get_close_matches(edge.source_port, src_out, n=1, cutoff=0.6)
            add(ErrorCategory.GRAPH_VALIDATION, "graph.invalid_source_port",
                f"The connection to '{label_of.get(edge.target)}' leaves '{label_of.get(edge.source)}' from output "
                f"'{edge.source_port}', which does not exist. Outputs: {allowed}.", edge_id=edge.id,
                node_id=edge.source,
                suggestion=(f"Did you mean '{close[0]}'? " if close else "")
                + "Reconnect the edge from one of the node's output handles.")
        if tgt is not None and not tgt.is_trigger and edge.target_port not in tgt_in:
            close = difflib.get_close_matches(edge.target_port, tgt_in, n=1, cutoff=0.6)
            add(ErrorCategory.GRAPH_VALIDATION, "graph.invalid_target_port",
                f"The connection from '{label_of.get(edge.source)}' enters '{label_of.get(edge.target)}' on input "
                f"'{edge.target_port}', which does not exist. Inputs: {', '.join(tgt_in) or 'none'}.",
                edge_id=edge.id, node_id=edge.target,
                suggestion=(f"Did you mean '{close[0]}'? " if close else "")
                + "Reconnect the edge to one of the node's inputs.")
    for nid, definition in definitions.items():
        spec = definition.dynamic_ports
        if spec is not None and spec.direction == "in":
            connected = {e.target_port for e in incoming.get(nid, [])}
            for port in ports[nid][0]:
                if port not in connected:
                    add(ErrorCategory.GRAPH_VALIDATION, "graph.unconnected_input",
                        f"Input '{port}' of '{node_by_id[nid].label}' is not connected.", node_id=nid,
                        suggestion="Connect a branch to every input, or reduce the number of inputs.")

    # ------------------------------------------------------------------ 4. structure: order, cycles, reachability
    indegree = {nid: 0 for nid in node_ids}
    for edge in graph_edges:
        indegree[edge.target] += 1
    heap = [(index[nid], nid) for nid, deg in indegree.items() if deg == 0]
    heapq.heapify(heap)
    order: List[str] = []
    while heap:
        _, nid = heapq.heappop(heap)
        order.append(nid)
        for edge in outgoing.get(nid, []):
            indegree[edge.target] -= 1
            if indegree[edge.target] == 0:
                heapq.heappush(heap, (index[edge.target], edge.target))
    if len(order) != len(node_ids):
        remaining = [n for n in node_ids if n not in set(order)]
        succ = {n: [e.target for e in outgoing.get(n, []) if e.target in set(remaining)] for n in remaining}
        for component in _cycle_components(remaining, succ):
            back, loop = _closing_edge(component, graph_edges, index)
            path = " → ".join(f"'{label_of.get(n, n)}'" for n in loop)
            if back is not None:
                add(ErrorCategory.GRAPH_VALIDATION, "graph.cycle",
                    f"The connection '{label_of.get(back.source)}' → '{label_of.get(back.target)}' closes a loop: "
                    f"{path}.", node_id=back.target, edge_id=back.id,
                    suggestion="Remove this connection. To repeat steps for each item of a list, use a Loop node.")
            else:
                add(ErrorCategory.GRAPH_VALIDATION, "graph.cycle", f"These nodes form a loop: {path}.",
                    node_id=component[0], suggestion="Remove the connection that leads back to an earlier node.")

    ancestors: Dict[str, Set[str]] = {nid: set() for nid in node_ids}
    for nid in order:
        for edge in outgoing.get(nid, []):
            ancestors[edge.target] |= ancestors[nid] | {nid}
    if trigger_id:
        for nid in order:
            if nid != trigger_id and trigger_id not in ancestors[nid]:
                add(ErrorCategory.GRAPH_VALIDATION, "graph.unreachable",
                    f"'{label_of[nid]}' is not connected to the trigger, so it would never run.", node_id=nid,
                    suggestion="Connect it to the trigger's path, or delete it.")

    # Loop Over Items bodies: nodes reachable from a loop's 'item' port run once per item.
    loop_bodies: Dict[str, List[str]] = {}
    body_owner: Dict[str, str] = {}
    position = {nid: i for i, nid in enumerate(order)}
    for loop_id in [nid for nid in order if definitions.get(nid) and definitions[nid].operation_id == "core.loop"]:
        body: Set[str] = set()
        stack = [e.target for e in outgoing.get(loop_id, []) if e.source_port == "item"]
        while stack:
            current = stack.pop()
            if current in body or current == loop_id:
                continue
            body.add(current)
            stack.extend(e.target for e in outgoing.get(current, []))
        loop_label = f"'{node_by_id[loop_id].label}'"
        for nid in sorted(body, key=lambda n: position.get(n, 0)):
            d = definitions.get(nid)
            if nid in body_owner:
                add(ErrorCategory.GRAPH_VALIDATION, "loop.nested_body",
                    f"'{label_of[nid]}' is inside more than one loop body.", node_id=nid)
            if d is not None and (d.is_trigger or d.operation_id in {"core.end", "core.loop", "hitl.approval"}):
                if d.operation_id == "core.loop":
                    kind = "nested loops are not supported"
                elif d.operation_id == "hitl.approval":
                    kind = "a run cannot pause for approval once per item"
                else:
                    kind = f"'{d.label}' nodes cannot run inside a loop body"
                add(ErrorCategory.GRAPH_VALIDATION, "loop.forbidden_in_body",
                    f"'{label_of[nid]}' is in the body of loop {loop_label}: {kind}.",
                    node_id=nid, suggestion="Connect it after the loop's 'done' output instead.")
            for e in incoming.get(nid, []):
                if e.source not in body and e.source != loop_id:
                    add(ErrorCategory.GRAPH_VALIDATION, "loop.outside_input",
                        f"'{label_of[nid]}' is in the body of loop {loop_label} but also receives a connection "
                        f"from '{label_of.get(e.source)}' outside the loop.", node_id=nid, edge_id=e.id,
                        suggestion="Feed loop-body nodes only from the loop's 'item' output or other body nodes; "
                                   "reference outside data with {{nodes.<id>.output...}}.")
                elif e.source == loop_id and e.source_port != "item":
                    add(ErrorCategory.GRAPH_VALIDATION, "loop.item_and_done",
                        f"'{label_of[nid]}' is reachable from both the 'item' and 'done' outputs of loop "
                        f"{loop_label}.", node_id=nid, edge_id=e.id)
        for e in outgoing.get(loop_id, []):
            if e.source_port == "done" and e.target in body:
                add(ErrorCategory.GRAPH_VALIDATION, "loop.done_into_body",
                    f"The 'done' output of loop {loop_label} leads back into its own body ('{label_of[e.target]}').",
                    node_id=loop_id, edge_id=e.id)
        loop_bodies[loop_id] = [nid for nid in order if nid in body]
        for nid in body:
            body_owner.setdefault(nid, loop_id)

    # ------------------------------------------------------------------ 5. references
    inferred: Optional[Dict[str, Dict[str, Any]]] = None

    def known_fields(source_id: str) -> Optional[List[str]]:
        """Output paths of ``source_id`` when they are reliable enough to check references against."""
        nonlocal inferred
        definition = definitions.get(source_id)
        if definition is None or definition.operation_id in _FIELD_CHECK_SKIP_OPS:
            return None
        config = node_by_id[source_id].config if isinstance(node_by_id[source_id].config, dict) else {}
        if definition.operation_id == "core.set" and config.get("keep_input"):
            return None  # upstream fields are merged in; they are not known statically
        if inferred is None:
            from app.engine.output_fields import infer_output_fields

            inferred = infer_output_fields(workflow, reg)
        info = inferred.get(source_id) or {}
        paths = [f["path"] for f in info.get("fields", [])]
        return paths if info.get("source") in _FIELD_CHECK_SOURCES and paths else None

    def check_field(node: NodeSchema, field_path: str, raw: str, expr: ParsedExpression, source_id: str,
                    path: str) -> None:
        if expr.has_default or not path:
            return
        known = known_fields(source_id)
        if known is None or path_is_known(path, known):
            return
        close = _closest_path(path, known)
        listed = ", ".join(sorted({_display_path(k) for k in known if k.count(".") <= 1 and "[" not in k})[:10])
        add(ErrorCategory.INVALID_MAPPING, "ref.unknown_field",
            f"'{{{{{raw.strip()}}}}}' reads '{_display_path(path)}', but '{label_of[source_id]}' does not produce "
            "that field.", node_id=node.id, field_=field_path, severity="warning",
            suggestion=(f"Did you mean '{close}'?" if close else f"Fields it produces: {listed}.") +
            " Add | default(<value>) if the field is optional.")

    for node in workflow.nodes:
        definition = definitions.get(node.id)
        lazy = set(definition.lazy_config_fields) if definition else set()
        raw_fields = set(definition.raw_config_fields) if definition else set()
        config_payload = ({k: v for k, v in node.config.items() if k not in raw_fields}
                          if raw_fields and isinstance(node.config, dict) else node.config)
        parents = [e.source for e in incoming.get(node.id, [])]
        for source_name, payload in (("config", config_payload), ("inputs", node.inputs)):
            for field_path, raw in iter_expressions(payload):
                where = f"{source_name}.{field_path}" if source_name == "inputs" else field_path
                try:
                    expr = parse_expression(raw, field_path)
                except NodeExecutionError as exc:
                    add(ErrorCategory.INVALID_MAPPING, "ref.syntax", exc.error.message, node_id=node.id,
                        field_=where)
                    continue
                top = field_path.split(".")[0].split("[")[0]
                in_body = node.id in body_owner
                if expr.root == "item" and not in_body and not (source_name == "config" and top in lazy):
                    add(ErrorCategory.INVALID_MAPPING, "ref.item_scope",
                        f"'{{{{{raw.strip()}}}}}' uses 'item', which is only available inside Filter rules and "
                        "inside a Loop body.", node_id=node.id, field_=where)
                if expr.root == "loop" and not in_body:
                    add(ErrorCategory.INVALID_MAPPING, "ref.loop_scope",
                        f"'{{{{{raw.strip()}}}}}' uses 'loop', which is only available inside a Loop "
                        "body.", node_id=node.id, field_=where)
                if expr.root == "trigger" and trigger_id:
                    check_field(node, where, raw, expr, trigger_id, _segments_path(expr.segments))
                if expr.root == "input" and not in_body and len(parents) == 1 \
                        and definitions.get(node.id) is not None and definitions[node.id].operation_id != "core.merge":
                    check_field(node, where, raw, expr, parents[0], _segments_path(expr.segments))
                ref = expr.node_id
                if ref is None:
                    continue
                if ref in body_owner and body_owner.get(node.id) != body_owner[ref]:
                    loop_id = body_owner[ref]
                    add(ErrorCategory.INVALID_MAPPING, "ref.loop_body",
                        f"'{{{{{raw.strip()}}}}}' reads '{label_of.get(ref, ref)}', which runs once per item inside "
                        f"loop '{label_of.get(loop_id, loop_id)}'.", node_id=node.id, field_=where,
                        suggestion=f"Use the collected results instead: {{{{nodes.{loop_id}.output.results}}}}.")
                    continue
                if ref not in index:
                    upstream = ancestors.get(node.id) or set(index) - {node.id}
                    add(ErrorCategory.INVALID_MAPPING, "ref.unknown_node",
                        f"'{{{{{raw.strip()}}}}}' references node '{ref}', which does not exist.",
                        node_id=node.id, field_=where, suggestion=unknown_node_suggestion(ref, upstream))
                elif ref == node.id:
                    add(ErrorCategory.INVALID_MAPPING, "ref.self",
                        f"'{{{{{raw.strip()}}}}}' references this node's own output, which does not exist yet "
                        "while it runs.", node_id=node.id, field_=where,
                        suggestion="Reference a node that runs before this one, or {{input...}}.")
                elif ref not in ancestors.get(node.id, set()):
                    add(ErrorCategory.INVALID_MAPPING, "ref.not_upstream",
                        f"'{{{{{raw.strip()}}}}}' references '{label_of[ref]}' ({ref}), which does not run before "
                        "this node on the same path.", node_id=node.id, field_=where,
                        suggestion="Connect that node before this one, or reference a node on this node's path.")
                else:
                    check_field(node, where, raw, expr, ref, _segments_path(expr.segments[2:]))

    # ------------------------------------------------------------------ 6. credentials
    for node in workflow.nodes:
        definition = definitions.get(node.id)
        auth = node.config.get("auth") if isinstance(node.config, dict) else None
        if isinstance(auth, dict) and auth.get("type") not in (None, "none") and not auth.get("credential_id"):
            add(ErrorCategory.MISSING_CREDENTIALS, "cred.required",
                f"'{auth.get('type')}' authentication needs a credential.", node_id=node.id,
                field_="auth.credential_id", field_label="Credential",
                suggestion="Select a credential, or set Authentication to 'none'.")
        if definition is not None and definition.operation_id == "http.request":
            host = placeholder_host(node.config.get("url") if isinstance(node.config, dict) else None)
            if host:
                add(ErrorCategory.SCHEMA_VALIDATION, "http.placeholder_url",
                    f"The URL calls the placeholder address '{host}'.", node_id=node.id, field_="url",
                    field_label="URL", severity="warning",
                    suggestion="Replace it with the real URL of the API you want to call.")
        if credential_ids is None or definition is None:
            continue
        types = credential_ids if isinstance(credential_ids, Mapping) else None
        for field_path, cred in _find_credential_ids(node.config):
            if cred and cred not in credential_ids:
                add(ErrorCategory.MISSING_CREDENTIALS, "cred.not_found",
                    "The selected credential does not exist or is not yours.", node_id=node.id, field_=field_path,
                    suggestion="Select one of your credentials, or create it under Credentials.")
        if isinstance(auth, dict) and types is not None:
            cred, expected = auth.get("credential_id"), _HTTP_AUTH_CREDENTIAL.get(str(auth.get("type")))
            if cred in types and expected and types[cred] != expected:
                add(ErrorCategory.MISSING_CREDENTIALS, "cred.wrong_type",
                    f"The selected credential is a '{types[cred]}' credential, but '{auth.get('type')}' "
                    f"authentication needs a '{expected}' credential.", node_id=node.id,
                    field_="auth.credential_id", field_label="Credential")
        _check_ai_keys(node, types, add)

    issues = _dedupe_and_sort(issues, index)
    valid = not any(i.severity == "error" for i in issues)
    return ExecutionPlan(
        valid=valid,
        issues=issues,
        order=order,
        trigger_node_id=trigger_id,
        ancestors=ancestors,
        incoming=dict(incoming),
        outgoing=dict(outgoing),
        definitions=definitions,
        loop_bodies=loop_bodies,
        body_owner=body_owner,
    )


def _dedupe_and_sort(issues: List[ValidationIssue], index: Mapping[str, int]) -> List[ValidationIssue]:
    """Drop repeated issues; errors first, then workflow-level issues, then by node position (stable)."""
    seen: Set[Tuple[Any, ...]] = set()
    unique: List[Tuple[int, ValidationIssue]] = []
    for seq, issue in enumerate(issues):
        key = (issue.code, issue.node_id, issue.edge_id, issue.field, issue.message)
        if key in seen:
            continue
        seen.add(key)
        unique.append((seq, issue))
    unique.sort(key=lambda p: (p[1].severity != "error", -1 if p[1].node_id is None else index.get(p[1].node_id, 0),
                               p[0]))
    return [issue for _, issue in unique]

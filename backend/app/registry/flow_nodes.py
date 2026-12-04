"""Trigger and flow-control node definitions added in Milestone 2."""

from typing import Any, Dict, List

from app.registry.configs import ChatTriggerConfig, FormTriggerConfig
from app.registry.output_hooks import path_segment
from app.schemas.registry import (
    ConfigField,
    NodeCategory,
    NodeDefinition,
    PortDataType,
    PortDefinition,
    PortType,
)


def _out(id_: str, name: str) -> PortDefinition:
    return PortDefinition(id=id_, name=name, port_type=PortType.OUTPUT, data_type=PortDataType.OBJECT)


def _in(id_: str, name: str) -> PortDefinition:
    return PortDefinition(id=id_, name=name, port_type=PortType.INPUT, data_type=PortDataType.ANY)


def infer_form(config: Dict[str, Any]) -> List[str]:
    paths = [".submission"]
    for field in config.get("fields") or []:
        if isinstance(field, dict) and field.get("key"):
            paths.append(".submission" + path_segment(str(field["key"])))
    return paths + [".submitted_at", ".form_id"]


def infer_chat(config: Dict[str, Any]) -> List[str]:
    return [".message", ".submitted_at"]


def trigger_definitions() -> List[NodeDefinition]:
    return [
        NodeDefinition(
            operation_id="core.chat_trigger",
            node_type="chat_trigger",
            aliases=["chat", "chat_input", "message_trigger"],
            label="Chat",
            category=NodeCategory.TRIGGERS,
            description="Starts the workflow when you send a message from its chat box. The message becomes "
                        "{{trigger.message}}.",
            inputs=[],
            outputs=[_out("out_message", "Message")],
            default_config={"placeholder": "Type a message…", "sample_message": ""},
            icon="message-square",
            tags=["trigger", "chat", "message", "text", "prompt", "user_input"],
            executable=True,
            status="ready",
            is_trigger=True,
            ports_in=[],
            ports_out=["main"],
            config_model=ChatTriggerConfig,
            id_prefix="chat_trigger",
            infer_output=infer_chat,
            ai_guidance="Use for workflows that start from text the user types (summarise, extract, classify, "
                        "answer). Reference the text as {{trigger.message}}. Put an example in sample_message.",
            ui_fields=[
                ConfigField(key="placeholder", label="Chat box placeholder", widget="text"),
                ConfigField(key="sample_message", label="Pre-filled message", widget="textarea",
                            help="Optional text that pre-fills the chat box."),
            ],
            output_schema={"type": "object", "properties": {
                "message": {"type": "string"}, "submitted_at": {"type": "string"}}},
        ),
        NodeDefinition(
            operation_id="core.form_trigger",
            node_type="form_trigger",
            label="Form",
            category=NodeCategory.TRIGGERS,
            description="Publishes a hosted form at a secret public URL. Each valid submission (validated on the "
                        "server) starts the workflow with the submitted fields.",
            inputs=[],
            outputs=[_out("out_submission", "Submission")],
            default_config={"title": "Contact us", "description": "",
                            "fields": [{"key": "name", "label": "Name", "type": "text", "required": True},
                                       {"key": "email", "label": "Email", "type": "email", "required": True}],
                            "submit_label": "Submit", "success_message": "Thank you! Your response has been received."},
            icon="form",
            tags=["trigger", "form", "public", "submission", "input"],
            executable=True,
            status="ready",
            is_trigger=True,
            ports_in=[],
            ports_out=["main"],
            config_model=FormTriggerConfig,
            id_prefix="form_trigger",
            infer_output=infer_form,
            ai_guidance="Output: {{trigger.submission.<field_key>}} for each configured field (typed: numbers "
                        "are numbers, checkboxes booleans), plus {{trigger.submitted_at}}.",
            ui_fields=[
                ConfigField(key="title", label="Form title", widget="text", required=True),
                ConfigField(key="description", label="Description", widget="textarea"),
                ConfigField(key="fields", label="Fields", widget="form_fields", required=True),
                ConfigField(key="submit_label", label="Submit button label", widget="text"),
                ConfigField(key="success_message", label="Success message", widget="textarea"),
            ],
            output_schema={"type": "object", "properties": {
                "submission": {"type": "object"}, "submitted_at": {"type": "string"}, "form_id": {"type": "string"}}},
        ),
    ]


def infer_merge(config: Dict[str, Any]) -> List[str]:
    mode = config.get("mode", "by_input")
    if mode == "append":
        return [".items", ".items[0]", ".count"]
    if mode == "merge_objects":
        return []
    try:
        count = max(2, min(5, int(config.get("inputs", 2))))
    except (TypeError, ValueError):
        count = 2
    return [f".input_{i}" for i in range(1, count + 1)]


def infer_loop(config: Dict[str, Any]) -> List[str]:
    return [".results", ".results[0]", ".count", ".succeeded", ".failed", ".errors", ".items"]


def infer_result(config: Dict[str, Any]) -> List[str]:
    return [".result", ".count"] if "items" in config else [".result", ".timestamp"]


def flow_control_definitions() -> List[NodeDefinition]:
    from app.registry.configs import (
        ArrayConfig,
        CodeConfig,
        DateTimeConfig,
        LoopConfig,
        MergeConfig,
        SwitchConfig,
        WaitConfig,
    )
    from app.registry.output_hooks import infer_passthrough
    from app.schemas.registry import DynamicPorts
    from app.schemas.workflow import RetryPolicy

    rule = {"left": "{{input.status}}", "operator": "eq", "right": "paid"}
    return [
        NodeDefinition(
            operation_id="core.switch",
            node_type="switch_router",
            label="Switch",
            category=NodeCategory.LOGIC_FLOW,
            description="Routes to one output per matching case (typed comparisons), or to 'default' when no case "
                        "matches. Passes the upstream data through unchanged.",
            inputs=[_in("in_val", "Input")],
            outputs=[_out("out_case", "Case outputs")],
            default_config={"mode": "first", "cases": [
                {"key": "case_1", "label": "Case 1", "conditions": {"combinator": "all", "rules": [rule]}}]},
            icon="route",
            tags=["logic", "switch", "router", "branch", "case"],
            executable=True,
            status="ready",
            ports_out=["default"],
            dynamic_ports=DynamicPorts(direction="out", source="list", config_key="cases", key_field="key",
                                       fixed=["default"]),
            config_model=SwitchConfig,
            # Cases are resolved one by one by the executor: with mode 'first', cases after the matching one are
            # never evaluated, so they may reference fields that this payload does not have.
            lazy_config_fields=["cases"],
            id_prefix="switch",
            infer_output=infer_passthrough,
            ai_guidance="Output ports are the case keys plus 'default'; connect edges with source_port set to a "
                        "case key or 'default'. mode 'first' takes the first matching case, 'all' every match.",
            ui_fields=[
                ConfigField(key="cases", label="Cases", widget="switch_cases", required=True,
                            supports_expressions=True,
                            help="Each case becomes an output port. Unmatched data goes to 'default'."),
                ConfigField(key="mode", label="Routing", widget="select", options=["first", "all"]),
            ],
            output_schema={"description": "Passes the upstream data through unchanged; the selected case is "
                                          "recorded in execution metadata."},
        ),
        NodeDefinition(
            operation_id="core.merge",
            node_type="merge_inputs",
            label="Merge",
            category=NodeCategory.LOGIC_FLOW,
            description="Combines the outputs of several branches into one object. Runs once, after every "
                        "connected branch has finished or been skipped (sequential synchronisation, not parallel "
                        "execution).",
            inputs=[_in("input_1", "Input 1"), _in("input_2", "Input 2")],
            outputs=[_out("out_merged", "Merged")],
            default_config={"inputs": 2, "mode": "by_input", "require": "all"},
            icon="merge",
            tags=["data", "merge", "combine", "join", "branches"],
            executable=True,
            status="ready",
            ports_in=["input_1", "input_2"],
            dynamic_ports=DynamicPorts(direction="in", source="count", config_key="inputs", prefix="input_",
                                       min_count=2, max_count=5),
            config_model=MergeConfig,
            id_prefix="merge",
            infer_output=infer_merge,
            ai_guidance="Input ports input_1..input_N (set target_port on incoming edges). mode by_input -> "
                        "{input_1: ..., input_2: ...}; append -> {items, count}; merge_objects -> one object. "
                        "require 'any' merges whatever arrived (e.g. after an If), 'all' fails when a branch "
                        "did not run.",
            ui_fields=[
                ConfigField(key="inputs", label="Number of inputs", widget="number"),
                ConfigField(key="mode", label="Combine as", widget="select",
                            options=["by_input", "append", "merge_objects"]),
                ConfigField(key="require", label="Inputs required", widget="select", options=["all", "any"],
                            help="'any' is needed when the inputs come from alternative branches (If/Switch)."),
            ],
            output_schema={"description": "by_input: {input_1, input_2, ...}; append: {items, count}; "
                                          "merge_objects: one merged object."},
        ),
        NodeDefinition(
            operation_id="core.loop",
            node_type="loop_items",
            label="Loop",
            category=NodeCategory.LOGIC_FLOW,
            description="Runs the nodes connected to the 'item' output once for every element of an array "
                        "({{item}} and {{loop.index}} are available there), collects each iteration's result, "
                        "then continues on the 'done' output.",
            inputs=[_in("in_items", "Items")],
            outputs=[_out("item", "Each item"), _out("done", "Done")],
            default_config={"items": "", "max_items": 100, "on_item_error": "stop", "timeout_seconds": 300},
            icon="repeat",
            tags=["logic", "loop", "iterate", "for each", "items", "batch"],
            executable=True,
            status="ready",
            ports_out=["item", "done"],
            config_model=LoopConfig,
            id_prefix="loop",
            infer_output=infer_loop,
            default_retry=RetryPolicy(max_attempts=1),
            default_timeout_seconds=60,
            ai_guidance="Connect the loop body from source_port 'item' (body nodes use {{item.<field>}} and "
                        "{{loop.index}}; they must not connect to nodes outside the body) and the continuation "
                        "from source_port 'done'. After the loop read {{nodes.<loop_id>.output.results}} (one "
                        "entry per item: the output of the body's last node). The last body node has NO outgoing "
                        "edge - never connect a body node to an End node; put the End node after 'done'.",
            ui_fields=[
                ConfigField(key="items", label="Items (array)", widget="expression", required=True,
                            supports_expressions=True, placeholder="{{trigger.records}}"),
                ConfigField(key="max_items", label="Maximum items", widget="number"),
                ConfigField(key="on_item_error", label="When an item fails", widget="select",
                            options=["stop", "continue"]),
                ConfigField(key="timeout_seconds", label="Loop timeout (seconds)", widget="number"),
            ],
            output_schema={"type": "object", "properties": {
                "results": {"type": "array"}, "count": {"type": "integer"}, "succeeded": {"type": "integer"},
                "failed": {"type": "integer"}, "errors": {"type": "array"}, "items": {"type": "array"}}},
        ),
        NodeDefinition(
            operation_id="core.wait",
            node_type="wait",
            aliases=["delay", "wait_node", "sleep"],
            label="Wait",
            category=NodeCategory.LOGIC_FLOW,
            description="Pauses the run for a duration (seconds, minutes, hours or days) or until a date/time, "
                        "then continues with its input unchanged. Long waits pause the run and survive a server "
                        "restart.",
            inputs=[_in("in_main", "Input")],
            outputs=[_out("out_main", "Output")],
            default_config={"mode": "duration", "amount": 5, "unit": "seconds", "timezone": "UTC"},
            icon="timer",
            tags=["logic", "wait", "delay", "pause", "sleep", "schedule", "timer"],
            executable=True,
            status="ready",
            is_async=True,
            config_model=WaitConfig,
            id_prefix="wait",
            infer_output=infer_passthrough,
            default_retry=RetryPolicy(max_attempts=1),
            default_timeout_seconds=120,
            ai_guidance="Passes its input through unchanged, so {{input...}} after it still reads the data from "
                        "before the wait. mode 'duration' uses amount + unit; mode 'until' waits until an ISO "
                        "date/time. Inside a Loop Over Items body only short waits (about a minute) are allowed.",
            ui_fields=[
                ConfigField(key="mode", label="Wait", widget="select", options=["duration", "until"],
                            help="duration: wait for an amount of time. until: wait until a date/time."),
                ConfigField(key="amount", label="Amount", widget="expression", supports_expressions=True,
                            placeholder="5", show_if={"mode": ["duration"]}),
                ConfigField(key="unit", label="Unit", widget="select",
                            options=["seconds", "minutes", "hours", "days"], show_if={"mode": ["duration"]}),
                ConfigField(key="until", label="Until (date/time)", widget="expression", supports_expressions=True,
                            placeholder="2026-12-01T09:00:00", show_if={"mode": ["until"]},
                            help="ISO-8601 date/time, or a {{reference}} to one."),
                ConfigField(key="timezone", label="Time zone", widget="text", placeholder="Europe/Berlin",
                            show_if={"mode": ["until"]},
                            help="Used when the date/time has no offset (e.g. 2026-12-01T09:00:00)."),
            ],
            output_schema={"description": "Passes the upstream data through unchanged; the wait (start, resume "
                                          "time, whether the run paused) is recorded in execution metadata."},
        ),
        NodeDefinition(
            operation_id="core.code",
            node_type="code",
            aliases=["python_code", "code_node"],
            label="Code",
            category=NodeCategory.LOGIC_FLOW,
            description="Runs your own Python in an isolated sandbox. Read input, nodes, trigger and execution, "
                        "use the standard library and preinstalled packages (numpy, pandas, ...), and `return` "
                        "the output. No network, files outside a temporary folder, or secrets.",
            inputs=[_in("in_main", "Input")],
            outputs=[_out("out_main", "Output")],
            default_config={"language": "python", "timeout_seconds": 30, "code": (
                "# Available: input (previous node output), nodes['<node_id>'], trigger, execution\n"
                "# Return the output of this node (dict, list, str, number, bool or None).\n"
                "data = input or {}\n"
                "return {\"received\": data}\n")},
            icon="code",
            tags=["code", "python", "script", "function", "custom", "pandas", "numpy", "transform"],
            executable=True,
            status="ready",
            config_model=CodeConfig,
            raw_config_fields=["code"],
            designer_allowed=False,
            id_prefix="code",
            default_retry=RetryPolicy(max_attempts=1),
            default_timeout_seconds=240,
            ui_fields=[
                ConfigField(key="code", label="Python code", widget="code", required=True,
                            help="Variables: input, nodes['<id>'], trigger, execution (and item, loop inside a "
                                 "loop). `return` the node output; print() goes to the logs. {{...}} is NOT "
                                 "resolved here - read data from the variables instead."),
                ConfigField(key="timeout_seconds", label="Timeout (seconds)", widget="number"),
            ],
            output_schema={"description": "Whatever the code returns (JSON-compatible). Fields are shown after "
                                          "the first run."},
        ),
        NodeDefinition(
            operation_id="core.datetime",
            node_type="date_time",
            label="Date & Time",
            category=NodeCategory.TOOLS_UTILITIES,
            description="Current time, format, parse, add/subtract durations, difference between dates, or the "
                        "start of an hour/day/week/month, in any IANA time zone.",
            inputs=[_in("in_data", "Input")],
            outputs=[_out("out_result", "Result")],
            default_config={"operation": "now", "timezone": "UTC"},
            icon="calendar",
            tags=["data", "date", "time", "timezone", "format", "duration"],
            executable=True,
            status="ready",
            config_model=DateTimeConfig,
            id_prefix="datetime",
            infer_output=infer_result,
            ai_guidance="Read the value with {{nodes.<id>.output.result}}.",
            ui_fields=[
                ConfigField(key="operation", label="Operation", widget="select",
                            options=["now", "format", "parse", "add", "subtract", "diff", "start_of"]),
                ConfigField(key="value", label="Date/time", widget="expression", supports_expressions=True,
                            placeholder="{{trigger.created_at}}",
                            show_if={"operation": ["format", "parse", "add", "subtract", "diff", "start_of"]}),
                ConfigField(key="other", label="Second date/time", widget="expression", supports_expressions=True,
                            show_if={"operation": ["diff"]}),
                ConfigField(key="amount", label="Amount", widget="number", show_if={"operation": ["add", "subtract"]}),
                ConfigField(key="unit", label="Unit", widget="select",
                            options=["seconds", "minutes", "hours", "days", "weeks"],
                            show_if={"operation": ["add", "subtract", "diff"]}),
                ConfigField(key="start_of", label="Start of", widget="select", options=["hour", "day", "week", "month"],
                            show_if={"operation": ["start_of"]}),
                ConfigField(key="format", label="Format (strftime)", widget="text", placeholder="%Y-%m-%d",
                            show_if={"operation": ["format"]}),
                ConfigField(key="timezone", label="Time zone", widget="text", placeholder="Europe/Berlin"),
            ],
            output_schema={"type": "object", "properties": {"result": {}, "timestamp": {"type": "number"}}},
        ),
        NodeDefinition(
            operation_id="core.array",
            node_type="array_ops",
            label="Array",
            category=NodeCategory.DATA_OPERATIONS,
            description="Sort, limit, de-duplicate, pluck a field, sum/average/min/max/count, flatten, chunk or "
                        "reverse an array.",
            inputs=[_in("in_items", "Items")],
            outputs=[_out("out_result", "Result")],
            default_config={"items": "", "operation": "count"},
            icon="list",
            tags=["data", "array", "list", "sort", "aggregate", "sum", "unique"],
            executable=True,
            status="ready",
            config_model=ArrayConfig,
            id_prefix="array",
            infer_output=infer_result,
            ai_guidance="Read the value with {{nodes.<id>.output.result}}; 'field' is a dot path inside each item.",
            ui_fields=[
                ConfigField(key="items", label="Items (array)", widget="expression", required=True,
                            supports_expressions=True, placeholder="{{nodes.http_1.output.body.items}}"),
                ConfigField(key="operation", label="Operation", widget="select",
                            options=["sort", "limit", "unique", "pluck", "sum", "avg", "min", "max", "count",
                                     "flatten", "chunk", "reverse"]),
                ConfigField(key="field", label="Field (dot path)", widget="text", placeholder="price",
                            show_if={"operation": ["sort", "unique", "pluck", "sum", "avg", "min", "max"]}),
                ConfigField(key="order", label="Order", widget="select", options=["asc", "desc"],
                            show_if={"operation": ["sort"]}),
                ConfigField(key="limit", label="Limit", widget="number", show_if={"operation": ["limit"]}),
                ConfigField(key="size", label="Chunk size", widget="number", show_if={"operation": ["chunk"]}),
            ],
            output_schema={"type": "object", "properties": {"result": {}, "count": {"type": "integer"}}},
        ),
    ]


def infer_approval(config: Dict[str, Any]) -> List[str]:
    return [".decision", ".approved", ".comment", ".decided_by", ".decided_at", ".title", ".data"]


def human_in_the_loop_definitions() -> List[NodeDefinition]:
    from app.registry.configs import ApprovalConfig

    return [
        NodeDefinition(
            operation_id="hitl.approval",
            node_type="approval",
            aliases=["human_approval", "approval_request", "manual_approval"],
            label="Approval",
            category=NodeCategory.HUMAN_IN_THE_LOOP,
            description="Pauses the run and asks a person to approve or reject. The same run then continues on "
                        "the 'approved' or 'rejected' output.",
            inputs=[_in("in_main", "Input")],
            outputs=[_out("out_approved", "Approved"), _out("out_rejected", "Rejected")],
            default_config={"title": "Please review", "description": "", "review_data": "{{input}}",
                            "on_reject": "branch"},
            icon="user-check",
            tags=["human", "approval", "review", "sign-off", "pause", "manual"],
            executable=True,
            status="ready",
            is_async=True,
            requires_approval=True,
            ports_in=["main"],
            ports_out=["approved", "rejected"],
            config_model=ApprovalConfig,
            id_prefix="approval",
            infer_output=infer_approval,
            ai_guidance="Pauses for a human decision. Connect output 'approved' to the next steps and "
                        "'rejected' to an alternative path (or set on_reject 'fail'). Put what the reviewer "
                        "needs in review_data, e.g. {{input}}. Not allowed inside a Loop body.",
            ui_fields=[
                ConfigField(key="title", label="Approval title", widget="text", required=True),
                ConfigField(key="description", label="Description", widget="textarea", supports_expressions=True,
                            help="Explain what to check. Expressions are resolved when the run pauses."),
                ConfigField(key="review_data", label="Data to review", widget="json_template",
                            supports_expressions=True,
                            help="Shown to the reviewer, e.g. {{input}} or {\"amount\": \"{{input.amount}}\"}."),
                ConfigField(key="on_reject", label="When rejected", widget="select", options=["branch", "fail"],
                            help="branch: continue on the 'rejected' output. fail: stop the run as failed."),
            ],
            output_schema={"type": "object", "properties": {
                "decision": {"type": "string", "enum": ["approved", "rejected"]}, "approved": {"type": "boolean"},
                "comment": {"type": ["string", "null"]}, "decided_by": {"type": "string"},
                "decided_at": {"type": "string"}, "title": {"type": "string"}, "data": {}}},
        ),
    ]


def flow_definitions() -> List[NodeDefinition]:
    return trigger_definitions() + flow_control_definitions() + human_in_the_loop_definitions()

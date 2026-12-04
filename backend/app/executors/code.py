"""Code node (core.code): user-written Python, executed only in the isolated code-runner service.

The code reads ``input`` (the previous node's output), ``nodes`` (outputs of the nodes that ran before it, by id),
``trigger``, ``execution`` and - inside a Loop Over Items body - ``item`` and ``loop``, and ``return``s the node
output (JSON-compatible). ``print`` output is captured into the execution logs. The backend sends only this JSON
data: no credentials, environment or database access ever reach the sandbox.
"""

from __future__ import annotations

import json
from typing import Any, Dict

from pydantic import BaseModel

from app.core.config import get_settings
from app.core.errors import ErrorCategory, NodeExecutionError
from app.engine.contracts import ExecutionContext, NodeExecutionResult, NodeExecutor
from app.executors import register
from app.registry.configs import CodeConfig
from app.services.code_runner import get_code_runner

MAX_LOGGED_STDOUT = 16_000

_ERROR_CATEGORY = {
    "TimeoutError": ErrorCategory.TIMEOUT,
    "MemoryLimitError": ErrorCategory.USAGE_LIMIT,
    "OutputTooLarge": ErrorCategory.USAGE_LIMIT,
    "InputTooLarge": ErrorCategory.USAGE_LIMIT,
    "OutputNotJSON": ErrorCategory.SCHEMA_VALIDATION,
    "SyntaxError": ErrorCategory.SCHEMA_VALIDATION,
}
_SUGGESTION = {
    "TimeoutError": "Make the code faster, process less data, or raise the node's timeout.",
    "MemoryLimitError": "Process less data at once (e.g. a Loop Over Items), or ask the administrator to raise "
                        "RUNNER_MEMORY_MB.",
    "OutputTooLarge": "Return less data (only the fields later nodes need).",
    "OutputNotJSON": "Return JSON-compatible values: dict, list, str, int, float, bool or None "
                     "(pandas DataFrames, numpy values and dates are converted automatically).",
    "SyntaxError": "Fix the Python syntax at the reported line.",
    "ImportError": "Only the Python standard library and the code runner's preinstalled packages are available.",
    "ModuleNotFoundError": "Only the Python standard library and the code runner's preinstalled packages are "
                           "available (numpy, pandas, python-dateutil, pytz, pydantic, beautifulsoup4, lxml, "
                           "PyYAML, openpyxl, Jinja2).",
}


def _jsonable_copy(value: Any) -> Any:
    """Round-trip through JSON so only plain data reaches the sandbox (same view as the expression engine)."""
    return json.loads(json.dumps(value, default=str))


@register
class CodeExecutor(NodeExecutor):
    operation_id = "core.code"
    config_model = CodeConfig

    async def execute(self, config: BaseModel, inputs: Dict[str, Any], ctx: ExecutionContext) -> NodeExecutionResult:
        assert isinstance(config, CodeConfig)
        settings = ctx.settings or get_settings()
        context: Dict[str, Any] = {
            "input": ctx.upstream,
            "nodes": dict(ctx.state),
            "trigger": ctx.trigger_output,
            "execution": {"id": ctx.execution_id, "workflow_id": ctx.workflow_id, "node_id": ctx.node_id,
                          "attempt": ctx.attempt},
        }
        if ctx.loop_context is not None:
            context.update(ctx.loop_context)
        context = _jsonable_copy(context)
        size = len(json.dumps(context).encode("utf-8"))
        if size > settings.CODE_MAX_INPUT_BYTES:
            raise NodeExecutionError(
                ErrorCategory.USAGE_LIMIT,
                f"The data available to the code is {size / 1_048_576:.1f} MB; the limit is "
                f"{settings.CODE_MAX_INPUT_BYTES / 1_048_576:.1f} MB.",
                suggestion="Reduce the data passed into this node (e.g. filter or limit it first).")
        # Leave the engine's node timeout a margin for an on-demand runner start and the HTTP round trip.
        timeout = max(1.0, min(config.timeout_seconds, settings.CODE_MAX_TIMEOUT_SECONDS, ctx.timeout_seconds - 5))

        result = await get_code_runner().run(config.code, context, timeout)

        stdout = str(result.get("stdout") or "")
        metadata: Dict[str, Any] = {"duration_ms": result.get("duration_ms"), "timeout_seconds": timeout,
                                    "stdout": stdout[:MAX_LOGGED_STDOUT],
                                    "stdout_truncated": bool(result.get("stdout_truncated"))
                                    or len(stdout) > MAX_LOGGED_STDOUT}
        if stdout:
            ctx.logger.info("print() output", {"stdout": stdout[:MAX_LOGGED_STDOUT]})
        if result.get("ok"):
            output = result.get("output")
            if output is None:
                ctx.logger.warning("The code returned nothing (None); use `return` to produce the node output.")
            return NodeExecutionResult(output=output, metadata=metadata)

        error = result.get("error") if isinstance(result.get("error"), dict) else {}
        kind = str(error.get("type") or "Error")
        message = str(error.get("message") or "The code failed.")
        line = error.get("line")
        where = f" (line {line})" if isinstance(line, int) else ""
        raise NodeExecutionError(
            _ERROR_CATEGORY.get(kind, ErrorCategory.NODE_EXECUTION),
            f"{kind}: {message}{where}"[:2000],
            field="code",
            suggestion=_SUGGESTION.get(kind, "Check the traceback and the print() output in the node details."),
            technical_detail=str(error.get("traceback") or "")[:4000] or None,
            details={"line": line, "stdout": stdout[:MAX_LOGGED_STDOUT]} if stdout or line else {},
        )

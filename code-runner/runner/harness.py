"""Runs ONE Code node execution. Started by server.py as a fresh process for every run.

Protocol: a JSON request on stdin ``{"code", "context", "limits", "workdir"}``; exactly one JSON result written to
the original stdout at the end: ``{"ok": true, "output", "stdout", "stdout_truncated"}`` or
``{"ok": false, "error": {"type", "message", "line", "traceback"}, "stdout", "stdout_truncated"}``.

Before any user code runs, this process lowers its own resource limits (memory, CPU time, file size, open files,
processes) as hard limits - user code cannot raise them again. In the container it already runs as an
unprivileged per-slot user with no network and no secrets in its environment (server.py starts it that way).

The user code is the *body* of a function, so ``return`` produces the node output; its line numbers are kept so
tracebacks point at the user's own lines.
"""

from __future__ import annotations

import ast
import base64
import builtins
import datetime as _dt
import decimal
import io
import json
import math
import os
import sys
import traceback
import uuid

CODE_FILENAME = "<code>"
FUNCTION_NAME = "__agentworks_main__"


class _CappedWriter(io.TextIOBase):
    """Collects print() output up to ``limit`` characters; the rest is counted but dropped."""

    def __init__(self, limit: int) -> None:
        self._parts: list[str] = []
        self._size = 0
        self._limit = limit
        self.truncated = False

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        if not isinstance(text, str):
            text = str(text)
        room = self._limit - self._size
        if room > 0:
            self._parts.append(text[:room])
            self._size += min(len(text), room)
        if len(text) > max(room, 0):
            self.truncated = True
        return len(text)

    def getvalue(self) -> str:
        return "".join(self._parts)


def _apply_limits(limits: dict) -> None:
    try:
        import resource
    except ImportError:  # not Linux (local development only; server.py refuses this when isolation is required)
        return

    def _set(name: str, value: int) -> None:
        kind = getattr(resource, name, None)
        if kind is not None and value > 0:
            resource.setrlimit(kind, (value, value))

    _set("RLIMIT_AS", int(limits.get("memory_bytes") or 0))
    _set("RLIMIT_CPU", int(limits.get("cpu_seconds") or 0))
    _set("RLIMIT_FSIZE", int(limits.get("file_bytes") or 0))
    _set("RLIMIT_NOFILE", int(limits.get("open_files") or 0))
    _set("RLIMIT_NPROC", int(limits.get("processes") or 0))
    if hasattr(resource, "RLIMIT_CORE"):
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def _compile(code: str):
    """Compile the code as the body of a function (keeps the user's line numbers)."""
    tree = ast.parse(code, filename=CODE_FILENAME, mode="exec")
    hoisted, body = [], []
    for stmt in tree.body:
        # `from x import *` is only allowed at module level; `from __future__` must come first.
        if isinstance(stmt, ast.ImportFrom) and (stmt.module == "__future__" or any(a.name == "*" for a in stmt.names)):
            hoisted.append(stmt)
        else:
            body.append(stmt)
    func_args = ast.arguments(posonlyargs=[], args=[], vararg=None, kwonlyargs=[], kw_defaults=[], kwarg=None,
                              defaults=[])
    kwargs = {"type_params": []} if sys.version_info >= (3, 12) else {}
    func = ast.FunctionDef(name=FUNCTION_NAME, args=func_args, body=body or [ast.Pass()], decorator_list=[],
                           returns=None, lineno=1, col_offset=0, **kwargs)
    module = ast.Module(body=hoisted + [func], type_ignores=[])
    ast.fix_missing_locations(module)
    return compile(module, CODE_FILENAME, "exec")


class _NotJSON(Exception):
    pass


def _jsonable(value, depth: int = 0):
    """Convert the return value to JSON-compatible data (pandas, numpy, dates, Decimal, sets ... included)."""
    if depth > 100:
        raise _NotJSON("The return value is nested more than 100 levels deep")
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k) if not isinstance(k, str) else k: _jsonable(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        items = sorted(value, key=repr) if isinstance(value, (set, frozenset)) else value
        return [_jsonable(v, depth + 1) for v in items]
    if isinstance(value, (_dt.datetime, _dt.date, _dt.time)):
        return value.isoformat()
    if isinstance(value, _dt.timedelta):
        return value.total_seconds()
    if isinstance(value, decimal.Decimal):
        return float(value) if value.is_finite() else None
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        try:
            return bytes(value).decode("utf-8")
        except UnicodeDecodeError:
            return base64.b64encode(bytes(value)).decode("ascii")
    module = type(value).__module__ or ""
    if module.startswith("pandas"):
        if hasattr(value, "to_dict") and hasattr(value, "columns"):  # DataFrame -> list of row objects
            return _jsonable(json.loads(value.to_json(orient="records", date_format="iso")), depth + 1)
        if hasattr(value, "to_dict"):  # Series
            return _jsonable(json.loads(value.to_json(date_format="iso")), depth + 1)
        if hasattr(value, "isoformat"):  # Timestamp
            try:
                return value.isoformat()
            except ValueError:  # NaT
                return None
    if module.startswith("numpy") and hasattr(value, "tolist"):
        return _jsonable(value.tolist(), depth + 1)
    raise _NotJSON(f"The return value contains a {type(value).__name__} object, which is not JSON-compatible")


def _user_frames(tb) -> tuple[int | None, str]:
    """(last user line, traceback text) keeping only frames from the user's code."""
    frames = [f for f in traceback.extract_tb(tb) if f.filename == CODE_FILENAME]
    if not frames:
        return None, ""
    lines = []
    for f in frames:
        where = "<top level>" if f.name == FUNCTION_NAME else f.name
        lines.append(f"  line {f.lineno}, in {where}" + (f"\n    {f.line.strip()}" if f.line else ""))
    return frames[-1].lineno, "Traceback (most recent call last):\n" + "\n".join(lines)


def main() -> None:
    request = json.loads(sys.stdin.read())
    limits = request.get("limits") or {}
    # Keep the real stdout for the result; route fd 1/2 (C extensions, os.write) to /dev/null.
    result_fd = os.dup(1)
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, 1)
    os.dup2(devnull, 2)
    result_out = os.fdopen(result_fd, "w", encoding="utf-8")

    workdir = request.get("workdir")
    if workdir:
        os.makedirs(workdir, mode=0o700, exist_ok=True)
        os.chdir(workdir)
        os.environ["HOME"] = workdir
        os.environ["TMPDIR"] = workdir
        import tempfile

        tempfile.tempdir = workdir

    _apply_limits(limits)
    capture = _CappedWriter(int(limits.get("stdout_chars") or 65536))
    sys.stdout = capture
    sys.stderr = capture
    max_output = int(limits.get("output_bytes") or 5 * 1024 * 1024)

    def finish(payload: dict) -> None:
        payload["stdout"] = capture.getvalue()
        payload["stdout_truncated"] = capture.truncated
        result_out.write(json.dumps(payload))
        result_out.flush()

    code = request.get("code") or ""
    context = request.get("context") or {}
    try:
        compiled = _compile(code)
    except SyntaxError as exc:
        finish({"ok": False, "error": {"type": "SyntaxError", "message": exc.msg or "invalid syntax",
                                       "line": exc.lineno, "traceback": ""}})
        return
    namespace = {"__name__": "__agentworks__", "__builtins__": builtins}
    for key in ("input", "nodes", "trigger", "execution", "item", "loop"):
        if key in context:
            namespace[key] = context[key]
    namespace.setdefault("nodes", {})
    namespace.setdefault("input", None)
    try:
        exec(compiled, namespace)  # defines the wrapper function only
        value = namespace[FUNCTION_NAME]()
    except MemoryError:
        line, tb_text = _user_frames(sys.exc_info()[2])
        finish({"ok": False, "error": {"type": "MemoryLimitError", "line": line, "traceback": tb_text,
                                       "message": "The code ran out of memory (memory limit reached)."}})
        return
    except SystemExit as exc:
        line, tb_text = _user_frames(sys.exc_info()[2])
        finish({"ok": False, "error": {"type": "SystemExit", "line": line, "traceback": tb_text,
                                       "message": f"The code called exit({exc.code!r}); use `return` instead."}})
        return
    except BaseException as exc:  # noqa: BLE001 - every user error is reported, never raised
        line, tb_text = _user_frames(sys.exc_info()[2])
        message = str(exc) or type(exc).__name__
        finish({"ok": False, "error": {"type": type(exc).__name__, "message": message[:2000], "line": line,
                                       "traceback": f"{tb_text}\n{type(exc).__name__}: {message[:2000]}".strip()}})
        return
    try:
        output = _jsonable(value)
        encoded = json.dumps(output, allow_nan=False)
    except _NotJSON as exc:
        finish({"ok": False, "error": {"type": "OutputNotJSON", "message": str(exc), "line": None, "traceback": ""}})
        return
    except (ValueError, TypeError, RecursionError) as exc:
        finish({"ok": False, "error": {"type": "OutputNotJSON", "line": None, "traceback": "",
                                       "message": f"The return value cannot be converted to JSON: {exc}"}})
        return
    if len(encoded.encode("utf-8")) > max_output:
        finish({"ok": False, "error": {"type": "OutputTooLarge", "line": None, "traceback": "",
                                       "message": f"The return value is larger than {max_output // 1024} KB."}})
        return
    finish({"ok": True, "output": output})


if __name__ == "__main__":
    main()

"""Code node (core.code): user Python executed by the code runner (code-runner/), never by the backend.

The end-to-end tests start the real runner server (code-runner/runner/server.py) as a subprocess with
``RUNNER_ISOLATION=off`` because the default suite runs on developer machines without Linux/root. The sandbox
itself (slot users, rlimits, no network, read-only container) is verified against the real container by
``test_code_runner_container.py`` (opt-in, ``-m live``).
"""

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import httpx
import pytest
from builders import edge, node, workflow
from conftest import wait_for_execution

from app.core.config import get_settings
from app.core.errors import NodeExecutionError
from app.registry.configs import CodeConfig
from app.services.code_runner import CodeRunnerClient, get_code_runner, set_code_runner

RUNNER_DIR = Path(__file__).resolve().parents[2] / "code-runner" / "runner"
sys.path.insert(0, str(RUNNER_DIR))
import harness  # noqa: E402  (code-runner/runner/harness.py)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def runner_url() -> Iterator[str]:
    port = _free_port()
    env = {**os.environ, "RUNNER_ISOLATION": "off", "RUNNER_PORT": str(port), "RUNNER_MAX_CONCURRENCY": "2",
           "RUNNER_MAX_TIMEOUT_SECONDS": "10", "RUNNER_QUEUE_WAIT_SECONDS": "5"}
    proc = subprocess.Popen([sys.executable, str(RUNNER_DIR / "server.py")], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            if httpx.get(f"{url}/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    else:
        proc.kill()
        raise RuntimeError("code runner did not start")
    yield url
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


@contextmanager
def runner_at(url: str) -> Iterator[None]:
    """Point the app's Code nodes at a runner already running at ``url`` for the duration of a test."""
    settings = get_settings()
    old = settings.CODE_RUNNER_URL
    previous = get_code_runner()
    settings.CODE_RUNNER_URL = url
    set_code_runner(CodeRunnerClient(settings))
    try:
        yield
    finally:
        settings.CODE_RUNNER_URL = old
        set_code_runner(previous)


def code_workflow(code: str, timeout: float = 10) -> dict:
    return workflow("Code test", [
        node("manual_trigger_1", "core.manual_trigger", {"sample_payload": {"orders": []}}),
        node("set_1", "core.set", {"fields": [{"name": "tax", "value": "0.2", "type": "number"}]}),
        node("code_1", "core.code", {"language": "python", "code": code, "timeout_seconds": timeout}),
        node("end_1", "core.end"),
    ], [edge("e1", "manual_trigger_1", "set_1"), edge("e2", "set_1", "code_1"), edge("e3", "code_1", "end_1")])


def create(client, headers, definition) -> str:
    res = client.post("/api/workflows", json={"definition": definition}, headers=headers)
    assert res.status_code == 201, res.text
    assert res.json()["validation"]["valid"], res.json()["validation"]["issues"]
    return res.json()["id"]


def run_code(client, headers, code: str, payload: dict, timeout: float = 10) -> dict:
    wf_id = create(client, headers, code_workflow(code, timeout))
    res = client.post(f"/api/workflows/{wf_id}/run", json={"input": payload}, headers=headers)
    assert res.status_code == 202, res.text
    return wait_for_execution(client, headers, res.json()["execution_id"], timeout=30)


def code_node(detail: dict) -> dict:
    return next(n for n in detail["nodes"] if n["node_id"] == "code_1")


ORDERS = {"orders": [{"sku": "a", "amount": 10.5}, {"sku": "b", "amount": 4.5}]}


# ------------------------------------------------------------------------------------------------ config
def test_code_config_checks_syntax_without_running_anything():
    assert CodeConfig.model_validate({"code": "return 1"}).code == "return 1"
    with pytest.raises(ValueError, match="syntax error on line 2"):
        CodeConfig.model_validate({"code": "x = 1\nif x\n  pass"})
    with pytest.raises(ValueError, match="code is empty"):
        CodeConfig.model_validate({"code": "   "})
    with pytest.raises(ValueError, match="KB limit"):
        CodeConfig.model_validate({"code": "#" * (get_settings().CODE_MAX_SOURCE_BYTES + 1)})


def test_braces_in_code_are_not_treated_as_references(app_client, auth_headers):
    code = 'label = f"{{literal}} {input}"\nreturn {"label": label, "raw": "{{nodes.missing.output}}"}'
    res = app_client.post("/api/workflows", json={"definition": code_workflow(code)}, headers=auth_headers)
    assert res.json()["validation"]["valid"], res.json()["validation"]["issues"]


def test_syntax_errors_are_reported_before_running(app_client, auth_headers):
    res = app_client.post("/api/workflows", json={"definition": code_workflow("return (")}, headers=auth_headers)
    issues = res.json()["validation"]["issues"]
    assert any(i["node_id"] == "code_1" and "syntax error" in i["message"] for i in issues)


def test_without_a_runner_or_docker_the_node_fails_clearly_not_faked(app_client, auth_headers):
    # conftest points CODE_RUNNER_URL and CODE_RUNNER_DOCKER_URL at a closed port: no runner, no Docker.
    final = run_code(app_client, auth_headers, "return 1", {})
    assert final["status"] == "failed"
    error = code_node(final)["error"]
    assert "not running" in error["message"] and "Docker proxy is not reachable" in error["message"]
    assert "CODE_RUNNER_URL" in error["suggestion"] and "docker compose up" in error["suggestion"]


# ------------------------------------------------------------------------------------------------ end to end
def test_code_reads_input_nodes_trigger_and_returns_the_output(app_client, auth_headers, runner_url):
    code = (
        "from statistics import mean\n"
        "orders = trigger['orders']\n"
        "total = sum(o['amount'] for o in orders)\n"
        "print('orders:', len(orders))\n"
        "return {'total': total, 'avg': mean(o['amount'] for o in orders), 'tax': input['tax'],\n"
        "        'tax_from_nodes': nodes['set_1']['tax'], 'node': execution['node_id']}\n"
    )
    with runner_at(runner_url):
        final = run_code(app_client, auth_headers, code, ORDERS)
    assert final["status"] == "completed", final
    assert final["output"] == {"total": 15.0, "avg": 7.5, "tax": 0.2, "tax_from_nodes": 0.2, "node": "code_1"}
    meta = code_node(final)["metadata"]
    assert meta["stdout"] == "orders: 2\n" and meta["stdout_truncated"] is False
    assert any(log["message"] == "print() output" for log in final["logs"])


def test_errors_show_the_users_line_and_type(app_client, auth_headers, runner_url):
    code = "x = 1\n\ndef boom(v):\n    return v / 0\n\nreturn boom(x)\n"
    with runner_at(runner_url):
        final = run_code(app_client, auth_headers, code, {})
    error = code_node(final)["error"]
    assert final["status"] == "failed" and error["message"] == "ZeroDivisionError: division by zero (line 4)"
    assert "line 6, in <top level>" in error["technical_detail"] and "line 4, in boom" in error["technical_detail"]
    assert "harness" not in error["technical_detail"]  # only the user's frames are shown


def test_pandas_and_numpy_results_are_converted(app_client, auth_headers, runner_url):
    # The runner starts `python -I` (no user site-packages), exactly like the container does.
    probe = subprocess.run([sys.executable, "-I", "-c", "import pandas, numpy"], capture_output=True)
    if probe.returncode != 0:
        pytest.skip("pandas/numpy are not installed for isolated Python here (the container test covers them)")
    code = (
        "import pandas as pd, numpy as np, datetime\n"
        "df = pd.DataFrame(trigger['orders'])\n"
        "return {'rows': df, 'sum': np.float64(df['amount'].sum()), 'arr': np.arange(3),\n"
        "        'when': datetime.date(2026, 1, 2), 'tags': {'b', 'a'}, 'nan': float('nan')}\n"
    )
    with runner_at(runner_url):
        final = run_code(app_client, auth_headers, code, ORDERS)
    assert final["status"] == "completed", code_node(final)["error"]
    assert final["output"] == {"rows": ORDERS["orders"], "sum": 15.0, "arr": [0, 1, 2], "when": "2026-01-02",
                               "tags": ["a", "b"], "nan": None}


def test_non_json_return_values_fail_clearly(app_client, auth_headers, runner_url):
    with runner_at(runner_url):
        final = run_code(app_client, auth_headers, "return {'f': lambda: 1}", {})
    error = code_node(final)["error"]
    assert error["category"] == "SCHEMA_VALIDATION" and "not JSON-compatible" in error["message"]


def test_infinite_loops_hit_the_timeout(app_client, auth_headers, runner_url):
    with runner_at(runner_url):
        started = time.time()
        final = run_code(app_client, auth_headers, "while True:\n    pass\n", {}, timeout=1)
    error = code_node(final)["error"]
    assert error["category"] == "TIMEOUT" and "did not finish within 1s" in error["message"]
    assert time.time() - started < 20


def test_code_cannot_see_server_secrets(app_client, auth_headers, runner_url):
    code = "import os\nreturn {k: v for k, v in os.environ.items() if 'SECRET' in k or 'KEY' in k or 'DATABASE' in k}"
    with runner_at(runner_url):
        final = run_code(app_client, auth_headers, code, {})
    assert final["status"] == "completed" and final["output"] == {}


def test_item_and_loop_are_available_inside_a_loop_body(app_client, auth_headers, runner_url):
    definition = workflow("loop code", [
        node("manual_trigger_1", "core.manual_trigger"),
        node("loop_1", "core.loop", {"items": "{{trigger.items}}"}),
        node("code_1", "core.code", {"code": "return item * 10 + loop['index']"}),
        node("end_1", "core.end", {"output": "{{nodes.loop_1.output.results}}"}),
    ], [edge("e1", "manual_trigger_1", "loop_1"), edge("e2", "loop_1", "code_1", "item"),
        edge("e3", "loop_1", "end_1", "done")])
    wf_id = create(app_client, auth_headers, definition)
    with runner_at(runner_url):
        res = app_client.post(f"/api/workflows/{wf_id}/run", json={"input": {"items": [1, 2, 3]}},
                              headers=auth_headers)
        final = wait_for_execution(app_client, auth_headers, res.json()["execution_id"], timeout=30)
    assert final["status"] == "completed" and final["output"] == [10, 21, 32]


# ------------------------------------------------------------------------------------------------ harness
def test_harness_wraps_code_as_a_function_body():
    namespace: dict = {"__builtins__": __builtins__}
    exec(harness._compile("from math import *\nx = sqrt(16)\nreturn x"), namespace)
    assert namespace[harness.FUNCTION_NAME]() == 4.0
    exec(harness._compile("pass"), namespace)  # no return -> None
    assert namespace[harness.FUNCTION_NAME]() is None


def test_harness_json_conversion():
    import datetime
    import decimal

    assert harness._jsonable({1: (1, 2), "d": decimal.Decimal("1.5"), "t": datetime.timedelta(minutes=1),
                              "b": b"hi", "inf": float("inf")}) == {"1": [1, 2], "d": 1.5, "t": 60.0, "b": "hi",
                                                                   "inf": None}
    with pytest.raises(harness._NotJSON):
        harness._jsonable(object())


# ------------------------------------------------------------------------------------------------ start / stop
class FakeDocker:
    """Docker proxy + runner double: the runner answers /health only after the container was started."""

    def __init__(self, exists: bool = True, allow_start: bool = True, state: str = "exited") -> None:
        self.state = state
        self.exists = exists
        self.allow_start = allow_start
        self.calls: list[str] = []

    def docker(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(f"{request.method} {request.url.path}")
        if not self.exists:
            return httpx.Response(404, json={"message": "No such container"})
        if request.method != "POST":
            return httpx.Response(403, text="Forbidden")  # the proxy allows only start/stop
        if request.url.path.endswith("/start"):
            if not self.allow_start:
                return httpx.Response(403, text="Forbidden")
            if self.state == "running":
                return httpx.Response(304)
            self.state = "running"
            return httpx.Response(204)
        if request.url.path.endswith("/stop"):
            if self.state != "running":
                return httpx.Response(304)
            self.state = "exited"
            return httpx.Response(204)
        return httpx.Response(404)

    def runner(self, request: httpx.Request) -> httpx.Response:
        if self.state != "running":
            raise httpx.ConnectError("connection refused")
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        body = json.loads(request.content)
        return httpx.Response(200, json={"ok": True, "output": {"echo": body["context"]}, "stdout": ""})


def on_demand_client(fake: FakeDocker, idle_minutes: float = 10) -> CodeRunnerClient:
    settings = get_settings()
    clone = type(settings).__new__(type(settings))
    clone.__dict__.update(settings.__dict__)
    clone.CODE_RUNNER_IDLE_MINUTES = idle_minutes
    clone.CODE_RUNNER_START_TIMEOUT_SECONDS = 3
    return CodeRunnerClient(clone, transport=httpx.MockTransport(fake.runner),
                            docker_transport=httpx.MockTransport(fake.docker))


def test_on_demand_starts_the_container_then_stops_it_when_idle():
    asyncio.run(_test_on_demand_starts_the_container_then_stops_it_when_idle())


async def _test_on_demand_starts_the_container_then_stops_it_when_idle():
    fake = FakeDocker()
    client = on_demand_client(fake, idle_minutes=0)
    result = await client.run("return input", {"input": 1}, 5)
    assert result["ok"] and result["output"] == {"echo": {"input": 1}}
    assert fake.calls == ["POST /containers/agentworks-code-runner/start"]
    assert await client.stop_if_idle() is True and fake.state == "exited"
    assert fake.calls[-1] == "POST /containers/agentworks-code-runner/stop"
    assert await client.stop_if_idle() is False  # already stopped


def test_on_demand_keeps_a_recently_used_runner():
    asyncio.run(_test_on_demand_keeps_a_recently_used_runner())


async def _test_on_demand_keeps_a_recently_used_runner():
    fake = FakeDocker()
    client = on_demand_client(fake, idle_minutes=10)
    await client.run("return 1", {}, 5)
    assert await client.stop_if_idle() is False and fake.state == "running"


def test_on_demand_reports_a_missing_container_and_a_refused_start():
    asyncio.run(_test_on_demand_reports_a_missing_container_and_a_refused_start())


async def _test_on_demand_reports_a_missing_container_and_a_refused_start():
    with pytest.raises(NodeExecutionError, match="does not exist"):
        await on_demand_client(FakeDocker(exists=False)).run("return 1", {}, 5)
    with pytest.raises(NodeExecutionError, match="refused to start"):
        await on_demand_client(FakeDocker(allow_start=False)).run("return 1", {}, 5)


def test_a_runner_started_with_the_stack_is_stopped_before_any_code_node_runs():
    asyncio.run(_test_a_runner_started_with_the_stack_is_stopped_before_any_code_node_runs())


async def _test_a_runner_started_with_the_stack_is_stopped_before_any_code_node_runs():
    fake = FakeDocker(state="running")  # `docker compose up` started it; no Code node has run
    client = on_demand_client(fake, idle_minutes=10)
    assert await client.stop_if_idle() is True and fake.state == "exited"
    calls = len(fake.calls)
    assert await client.stop_if_idle() is False and len(fake.calls) == calls  # known stopped: no more calls
    await client.run("return 1", {}, 5)  # a Code node starts it again
    assert fake.state == "running" and fake.calls[-1].endswith("/start")


def test_a_hand_started_runner_without_docker_is_used_and_never_stopped():
    asyncio.run(_test_a_hand_started_runner_without_docker_is_used_and_never_stopped())


async def _test_a_hand_started_runner_without_docker_is_used_and_never_stopped():
    fake = FakeDocker(state="running")

    def no_proxy(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no docker here")

    settings = on_demand_client(fake, idle_minutes=0)._settings
    client = CodeRunnerClient(settings, transport=httpx.MockTransport(fake.runner),
                              docker_transport=httpx.MockTransport(no_proxy))
    assert (await client.run("return input", {"input": 2}, 5))["output"] == {"echo": {"input": 2}}
    assert await client.stop_if_idle() is False and fake.state == "running"
    assert await client.stop_if_idle() is False  # no retry loop against a missing proxy

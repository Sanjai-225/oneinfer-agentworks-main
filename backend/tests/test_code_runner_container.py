"""Opt-in checks against the REAL code-runner container (the sandbox), run with ``-m live``.

Start the hardened container exactly as docker-compose.yml does, but reachable from the host, e.g.::

    docker build -t agentworks-code-runner:latest code-runner
    docker run -d --name aw-cr-check -p 127.0.0.1:18080:8080 --read-only --tmpfs /tmp:size=256m,mode=1777 \\
      --cap-drop ALL --cap-add SETUID --cap-add SETGID --security-opt no-new-privileges:true \\
      --memory 1g --cpus 1 --pids-limit 256 agentworks-code-runner:latest
    set CODE_RUNNER_TEST_URL=http://127.0.0.1:18080   (PowerShell: $env:CODE_RUNNER_TEST_URL=...)
    python -m pytest -m live tests/test_code_runner_container.py

(``-p`` puts it on a normal bridge network, so the "no network" guarantee of the compose ``sandbox`` network is
not exercised here; everything else is.)
"""

import os

import httpx
import pytest

pytestmark = pytest.mark.live
URL = os.environ.get("CODE_RUNNER_TEST_URL", "").strip().rstrip("/")


def run(code: str, timeout: float = 10, context: dict | None = None) -> dict:
    if not URL:
        pytest.skip("set CODE_RUNNER_TEST_URL to a running code-runner container")
    res = httpx.post(f"{URL}/run", json={"code": code, "context": context or {"input": {"x": 1}},
                                         "timeout_seconds": timeout}, timeout=90)
    assert res.status_code == 200, res.text
    return res.json()


def test_health_reports_isolation_and_packages():
    if not URL:
        pytest.skip("set CODE_RUNNER_TEST_URL")
    body = httpx.get(f"{URL}/health", timeout=5).json()
    assert body["status"] == "ok" and body["isolation"] is True
    assert {"numpy", "pandas"} <= set(body["packages"])


def test_libraries_work_and_results_are_converted():
    result = run("import pandas as pd, numpy as np\ndf = pd.DataFrame([{'a': 1}, {'a': 2}])\n"
                 "return {'sum': np.int64(df.a.sum()), 'rows': df, 'in': input}")
    assert result["ok"] and result["output"] == {"sum": 3, "rows": [{"a": 1}, {"a": 2}], "in": {"x": 1}}


def test_runs_as_an_unprivileged_user_without_secrets():
    result = run("import os\nreturn {'uid': os.getuid(), 'env': sorted(os.environ)}")
    assert result["output"]["uid"] >= 20000
    assert not [k for k in result["output"]["env"] if any(w in k for w in ("KEY", "SECRET", "TOKEN", "DATABASE"))]


@pytest.mark.parametrize("code, error_type", [
    ("open('/app/runner/x.py', 'w').write('x')", "OSError"),         # read-only filesystem
    ("import os\nreturn os.listdir('/tmp/agentworks-io')", "PermissionError"),  # other runs' inputs
    ("return open('/proc/1/environ').read()", "PermissionError"),   # the server's environment
    ("import os\nos.setuid(0)", "PermissionError"),                 # no way back to root
    ("x = bytearray(2 * 1024 ** 3)", "MemoryLimitError"),
    ("open('big', 'wb').write(b'0' * (64 * 1024 ** 2))", "OSError"),  # file size limit
])
def test_sandbox_limits_hold(code, error_type):
    result = run(code)
    assert result["ok"] is False and result["error"]["type"] == error_type, result


def test_cpu_loops_are_stopped():
    result = run("while True:\n    pass", timeout=2)
    assert result["error"]["type"] == "TimeoutError"


def test_fork_bombs_are_contained_and_nothing_survives_a_run():
    bomb = ("import os\nn = 0\ntry:\n    while True:\n        if os.fork() == 0:\n"
            "            import time; time.sleep(30)\n            os._exit(0)\n        n += 1\n"
            "except OSError:\n    return n")
    assert run(bomb, timeout=5)["output"] < 100
    # The bomb's children were killed after its run, so this run (any slot) can start processes again.
    spawn = run("import subprocess\nreturn subprocess.run(['true']).returncode")
    assert spawn["ok"] and spawn["output"] == 0

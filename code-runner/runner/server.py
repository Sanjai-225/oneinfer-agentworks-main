"""AgentWorks code runner: executes Code node Python in a sandbox. Stdlib only (no web framework).

Endpoints
- ``GET /health``  -> ``{"status": "ok", "isolation": true, "python": "3.12.x", "packages": {...}}``
- ``POST /run``    body ``{"code": str, "context": {...}, "timeout_seconds": float}`` -> harness result JSON
                   (always HTTP 200 for a finished run, also when the user's code failed); 503 when every slot
                   is busy; 400/413 for invalid requests.

Isolation (``RUNNER_ISOLATION=required``, the default and the only mode the container uses)
- The container: no secrets (no env file), no internet (internal Docker network), read-only root filesystem,
  every Linux capability dropped except SETUID/SETGID (needed to switch to the slot users), no-new-privileges,
  memory / CPU / process limits (see docker-compose.yml).
- Every run: a fresh ``python -I harness.py`` process running as an unprivileged per-slot user (uid
  RUNNER_SLOT_UID_BASE + slot) in its own process group, with hard rlimits for memory, CPU time, file size,
  open files and processes, a private 0700 working directory, and a wall-clock limit. Runs in different slots
  cannot see each other's files or signal each other's processes.
- After every run (finished, failed or timed out) all processes of that slot user are killed and its working
  directory is deleted, so nothing a run starts survives into the next one.

``RUNNER_ISOLATION=off`` runs the harness as the current user without slot users (local development and the
backend test-suite on machines without Linux/root only). It is never used by the container.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
HARNESS = os.path.join(HERE, "harness.py")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


PORT = _env_int("RUNNER_PORT", 8080)
ISOLATION = (os.getenv("RUNNER_ISOLATION", "required").strip() or "required").lower()
ISOLATED = ISOLATION != "off"
MAX_CONCURRENCY = max(1, _env_int("RUNNER_MAX_CONCURRENCY", 2))
QUEUE_WAIT_SECONDS = max(1, _env_int("RUNNER_QUEUE_WAIT_SECONDS", 30))
MAX_TIMEOUT_SECONDS = max(1, _env_int("RUNNER_MAX_TIMEOUT_SECONDS", 120))
MEMORY_MB = max(64, _env_int("RUNNER_MEMORY_MB", 512))
MAX_PROCESSES = max(8, _env_int("RUNNER_MAX_PROCESSES", 64))
MAX_FILE_MB = max(1, _env_int("RUNNER_MAX_FILE_MB", 32))
MAX_OUTPUT_BYTES = max(1024, _env_int("RUNNER_MAX_OUTPUT_BYTES", 5 * 1024 * 1024))
MAX_STDOUT_CHARS = max(1024, _env_int("RUNNER_MAX_STDOUT_CHARS", 65536))
MAX_REQUEST_BYTES = max(1024, _env_int("RUNNER_MAX_REQUEST_BYTES", 8 * 1024 * 1024))
SLOT_UID_BASE = _env_int("RUNNER_SLOT_UID_BASE", 20000)
WORK_ROOT = os.getenv("RUNNER_WORK_ROOT", os.path.join(tempfile.gettempdir(), "agentworks-runs"))
IO_ROOT = os.getenv("RUNNER_IO_ROOT", os.path.join(tempfile.gettempdir(), "agentworks-io"))
PACKAGES = ("numpy", "pandas", "python-dateutil", "pytz", "pydantic", "beautifulsoup4", "lxml", "PyYAML",
            "openpyxl", "Jinja2")

# Kills every process of the calling (slot) user except itself, then removes the run's working directory.
_CLEANUP = ("import os, shutil, signal, sys\n"
            "try:\n    os.kill(-1, signal.SIGKILL)\nexcept OSError:\n    pass\n"
            "shutil.rmtree(sys.argv[1], ignore_errors=True)\n")


def _child_env(workdir: str) -> Dict[str, str]:
    # Nothing from the server's own environment is passed on.
    return {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
            "HOME": workdir, "TMPDIR": workdir, "MPLCONFIGDIR": workdir, "PYTHONDONTWRITEBYTECODE": "1",
            "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
            "NUMEXPR_NUM_THREADS": "1", "PYTHONIOENCODING": "utf-8"}


class Slot:
    def __init__(self, index: int) -> None:
        self.index = index
        self.uid = SLOT_UID_BASE + index


_slots: "queue.Queue[Slot]" = queue.Queue()


def _user_kwargs(slot: Slot) -> Dict[str, Any]:
    if ISOLATED:
        return {"user": slot.uid, "group": slot.uid, "extra_groups": [], "process_group": 0}
    return {"start_new_session": True} if os.name == "posix" else {}


def _cleanup(slot: Slot, proc: Optional[subprocess.Popen], workdir: str) -> None:
    if ISOLATED:
        try:
            subprocess.run([sys.executable, "-I", "-c", _CLEANUP, workdir], env=_child_env("/"), timeout=15,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           **{k: v for k, v in _user_kwargs(slot).items() if k != "process_group"})
        except (subprocess.SubprocessError, OSError) as exc:
            print(f"[runner] slot {slot.index} cleanup failed: {type(exc).__name__}", file=sys.stderr)
    else:
        if proc is not None and proc.poll() is None:
            try:
                if os.name == "posix":
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
            except OSError:
                pass
        shutil.rmtree(workdir, ignore_errors=True)
    if proc is not None:
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def _signal_error(returncode: int) -> Dict[str, Any]:
    sig = -returncode if returncode < 0 else None
    if sig == getattr(signal, "SIGXCPU", -1):
        return {"type": "TimeoutError", "message": "The code used more CPU time than allowed."}
    if sig == getattr(signal, "SIGXFSZ", -1):
        return {"type": "OutputTooLarge", "message": f"The code wrote a file larger than {MAX_FILE_MB} MB."}
    if sig == getattr(signal, "SIGKILL", -2):
        return {"type": "MemoryLimitError",
                "message": "The code was killed by the system (most likely the memory limit)."}
    if sig is not None:
        return {"type": "Crash", "message": f"The code crashed (signal {sig})."}
    return {"type": "Crash", "message": f"The code process exited unexpectedly (exit code {returncode})."}


def run_job(request: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    code, context = request.get("code"), request.get("context") or {}
    if not isinstance(code, str) or not isinstance(context, dict):
        return 400, {"detail": "'code' must be a string and 'context' an object."}
    try:
        timeout = float(request.get("timeout_seconds") or 30)
    except (TypeError, ValueError):
        return 400, {"detail": "'timeout_seconds' must be a number."}
    timeout = max(1.0, min(timeout, float(MAX_TIMEOUT_SECONDS)))
    try:
        slot = _slots.get(timeout=QUEUE_WAIT_SECONDS)
    except queue.Empty:
        return 503, {"detail": "All code runner slots are busy."}
    run_id = uuid.uuid4().hex
    io_dir = tempfile.mkdtemp(prefix="run-", dir=IO_ROOT)  # root-only (0700): the run cannot read other inputs
    workdir = os.path.join(WORK_ROOT, f"slot{slot.index}-{run_id}")
    proc: Optional[subprocess.Popen] = None
    started = time.monotonic()
    try:
        limits = {"memory_bytes": MEMORY_MB * 1024 * 1024, "cpu_seconds": int(timeout) + 1,
                  "file_bytes": MAX_FILE_MB * 1024 * 1024, "open_files": 256, "processes": MAX_PROCESSES,
                  "stdout_chars": MAX_STDOUT_CHARS, "output_bytes": MAX_OUTPUT_BYTES}
        in_path, out_path = os.path.join(io_dir, "in.json"), os.path.join(io_dir, "out.json")
        with open(in_path, "w", encoding="utf-8") as fh:
            json.dump({"code": code, "context": context, "limits": limits, "workdir": workdir}, fh)
        timed_out = False
        with open(in_path, "rb") as fin, open(out_path, "wb") as fout:
            proc = subprocess.Popen([sys.executable, "-I", HARNESS], stdin=fin, stdout=fout,
                                    stderr=subprocess.DEVNULL, env=_child_env(workdir), cwd="/" if os.name ==
                                    "posix" else None, close_fds=True, **_user_kwargs(slot))
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
        duration_ms = round((time.monotonic() - started) * 1000, 1)
        _cleanup(slot, proc, workdir)
        if timed_out:
            body: Dict[str, Any] = {"ok": False, "error": {"type": "TimeoutError", "line": None, "traceback": "",
                                                           "message": f"The code did not finish within {timeout:g}s."}}
        else:
            with open(out_path, "rb") as fh:
                raw = fh.read(MAX_OUTPUT_BYTES + MAX_STDOUT_CHARS * 4 + 65536)
            try:
                body = json.loads(raw.decode("utf-8"))
                if not isinstance(body, dict) or "ok" not in body:
                    raise ValueError("bad result")
            except ValueError:
                error = _signal_error(proc.returncode if proc.returncode is not None else -1)
                body = {"ok": False, "error": {**error, "line": None, "traceback": ""}}
        body["duration_ms"] = duration_ms
        body.setdefault("stdout", "")
        print(f"[runner] run {run_id[:8]} slot={slot.index} ok={body.get('ok')} {duration_ms}ms", file=sys.stderr)
        return 200, body
    finally:
        if proc is not None and proc.poll() is None:
            _cleanup(slot, proc, workdir)
        shutil.rmtree(io_dir, ignore_errors=True)
        _slots.put(slot)


def _installed_packages() -> Dict[str, str]:
    from importlib import metadata

    found: Dict[str, str] = {}
    for name in PACKAGES:
        try:
            found[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            pass
    return found


_INFO: Dict[str, Any] = {}


class Handler(BaseHTTPRequestHandler):
    server_version = "AgentWorksCodeRunner/1"

    def log_message(self, fmt: str, *args: Any) -> None:  # request lines only; never bodies
        if self.path != "/health":
            sys.stderr.write("[runner] %s\n" % (fmt % args))

    def _send(self, status: int, body: Dict[str, Any]) -> None:
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/health":
            self._send(200, {"status": "ok", **_INFO})
        else:
            self._send(404, {"detail": "Not found."})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/run":
            self._send(404, {"detail": "Not found."})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length <= 0:
            self._send(400, {"detail": "A JSON body is required."})
            return
        if length > MAX_REQUEST_BYTES:
            self._send(413, {"detail": f"The request is larger than {MAX_REQUEST_BYTES // 1048576} MB."})
            return
        try:
            request = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._send(400, {"detail": "The body is not valid JSON."})
            return
        if not isinstance(request, dict):
            self._send(400, {"detail": "The body must be a JSON object."})
            return
        status, body = run_job(request)
        self._send(status, body)


def _check_isolation() -> None:
    if not ISOLATED:
        print("[runner] WARNING: RUNNER_ISOLATION=off - user code runs WITHOUT the sandbox. Development only.",
              file=sys.stderr)
        return
    if not sys.platform.startswith("linux") or not hasattr(os, "geteuid") or os.geteuid() != 0:
        sys.exit("[runner] RUNNER_ISOLATION=required needs Linux and a root server process (with only "
                 "CAP_SETUID/CAP_SETGID) to switch each run to its slot user. Use the code-runner container.")
    probe = subprocess.run([sys.executable, "-I", "-c", "import os; print(os.getuid())"], capture_output=True,
                           text=True, env=_child_env("/"), timeout=20,
                           **{k: v for k, v in _user_kwargs(Slot(0)).items() if k != "process_group"})
    if probe.returncode != 0 or probe.stdout.strip() != str(SLOT_UID_BASE):
        sys.exit("[runner] Could not switch to an unprivileged slot user (needs CAP_SETUID and CAP_SETGID).")


def main() -> None:
    _check_isolation()
    os.makedirs(WORK_ROOT, exist_ok=True)
    os.makedirs(IO_ROOT, exist_ok=True)
    if os.name == "posix":
        os.chmod(WORK_ROOT, 0o1733)  # slot users create their own 0700 dirs here but cannot list others
        os.chmod(IO_ROOT, 0o700)
    for i in range(MAX_CONCURRENCY):
        _slots.put(Slot(i))
    _INFO.update({"isolation": ISOLATED, "python": sys.version.split()[0], "slots": MAX_CONCURRENCY,
                  "memory_mb": MEMORY_MB, "max_timeout_seconds": MAX_TIMEOUT_SECONDS,
                  "packages": _installed_packages()})
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.daemon_threads = True
    print(f"[runner] listening on :{PORT} (isolation={'on' if ISOLATED else 'OFF'}, slots={MAX_CONCURRENCY})",
          file=sys.stderr)
    stop = threading.Event()

    def _shutdown(*_: Any) -> None:
        if not stop.is_set():
            stop.set()
            threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    server.serve_forever()


if __name__ == "__main__":
    main()

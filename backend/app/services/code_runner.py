"""Client for the isolated code-runner service that executes Code nodes (user-written Python).

The backend never runs user code itself. It sends the code and the node's input data (JSON, no secrets) to the
code-runner container, which runs every execution in a fresh, separately jailed Python process with no network,
no secrets and CPU / memory / file / process limits (see ``code-runner/``).

The runner only runs while workflows that contain a Code node are running:

- When a Code node runs and nothing answers at ``CODE_RUNNER_URL``, the backend starts the runner container
  through the start/stop-only Docker proxy (``CODE_RUNNER_DOCKER_URL``) and waits until it is healthy.
- An idle reaper stops the container again after ``CODE_RUNNER_IDLE_MINUTES`` without Code node runs. A runner
  that ``docker compose up`` started together with the stack is stopped at the first check, since no Code node
  has used it yet.
- Workflows without a Code node never touch the runner or the Docker proxy.

The backend itself never gets the Docker socket: the proxy allows only container start and stop. If neither the
runner nor the proxy is reachable (e.g. no Docker on a development machine), Code nodes fail with a clear error;
a runner started by hand at ``CODE_RUNNER_URL`` is used as-is.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, Optional
from urllib.parse import quote

import httpx

from app.core.config import Settings, get_settings
from app.core.errors import ErrorCategory, NodeExecutionError

logger = logging.getLogger(__name__)

_NO_DOCKER = ("Start Docker so the code-runner and docker-proxy containers exist (`docker compose up -d`), or "
              "start a code runner yourself at CODE_RUNNER_URL (see docs/PRODUCTION_DEPLOYMENT.md, \"Code node\"). "
              "Without a runner, use Set, Transform, Filter or Array operations instead of this node.")


class CodeRunnerClient:
    def __init__(self, settings: Optional[Settings] = None, *,
                 transport: Optional[httpx.AsyncBaseTransport] = None,
                 docker_transport: Optional[httpx.AsyncBaseTransport] = None) -> None:
        self._settings = settings or get_settings()
        self._transport = transport
        self._docker_transport = docker_transport
        self._lock = asyncio.Lock()
        self._active = 0
        # No Code node has run yet: a runner the stack started on its own is stopped at the first idle check.
        self._last_used = float("-inf")
        # False once the container is known to be stopped (or cannot be controlled); a Code node run resets it.
        self._may_be_running = True
        self._proxy_warned = False
        self._reaper: Optional[asyncio.Task[None]] = None

    # ------------------------------------------------------------------ HTTP helpers
    def _runner_client(self, timeout: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self._settings.CODE_RUNNER_URL, timeout=timeout,
                                 transport=self._transport, trust_env=False)

    def _docker_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self._settings.CODE_RUNNER_DOCKER_URL, timeout=15.0,
                                 transport=self._docker_transport, trust_env=False)

    async def healthy(self) -> bool:
        try:
            async with self._runner_client(3.0) as client:
                res = await client.get("/health")
            return res.status_code == 200 and res.json().get("status") == "ok"
        except (httpx.HTTPError, ValueError):
            return False

    # ------------------------------------------------------------------ container control
    # The Docker proxy allows exactly two calls: POST /containers/<name>/start and POST /containers/<name>/stop.
    # Docker answers 204 (done), 304 (already in that state) or 404 (no such container); 403 comes from the proxy.
    def _container_path(self, action: str) -> str:
        return f"/containers/{quote(self._settings.CODE_RUNNER_CONTAINER, safe='')}/{action}"

    def _missing(self) -> NodeExecutionError:
        return NodeExecutionError(
            ErrorCategory.UNSUPPORTED_CAPABILITY,
            f"The code runner container '{self._settings.CODE_RUNNER_CONTAINER}' does not exist.",
            suggestion="Run `docker compose up -d` so the code-runner container is created, or set "
                       "CODE_RUNNER_CONTAINER to its name.")

    async def ensure_running(self) -> None:
        """Make sure the runner answers; start its container first when it does not."""
        if await self.healthy():
            return
        async with self._lock:
            if await self.healthy():
                return
            try:
                async with self._docker_client() as client:
                    res = await client.post(self._container_path("start"))
            except httpx.HTTPError as exc:
                raise NodeExecutionError(
                    ErrorCategory.PROVIDER_ERROR,
                    f"The code runner is not running at {self._settings.CODE_RUNNER_URL} and could not be started: "
                    "the Docker proxy is not reachable.", retryable=True,
                    technical_detail=f"{type(exc).__name__}: {str(exc)[:200]}", suggestion=_NO_DOCKER) from exc
            if res.status_code == 404:
                raise self._missing()
            if res.status_code == 403:
                raise NodeExecutionError(
                    ErrorCategory.UNSUPPORTED_CAPABILITY, "The Docker proxy refused to start the code runner.",
                    suggestion="Set POST=1 and ALLOW_START=1 on the docker-proxy service (see docker-compose.yml).")
            if res.status_code not in (204, 304):
                raise NodeExecutionError(ErrorCategory.PROVIDER_ERROR,
                                         f"Docker could not start the code runner (HTTP {res.status_code}).",
                                         technical_detail=res.text[:300])
            if res.status_code == 204:
                logger.info("Started the code runner container")
            deadline = time.monotonic() + self._settings.CODE_RUNNER_START_TIMEOUT_SECONDS
            while time.monotonic() < deadline:
                if await self.healthy():
                    return
                await asyncio.sleep(0.5)
            raise NodeExecutionError(
                ErrorCategory.TIMEOUT, "The code runner was started but did not become ready in "
                f"{self._settings.CODE_RUNNER_START_TIMEOUT_SECONDS:g}s.", retryable=True,
                suggestion="Check `docker compose logs code-runner`.")

    async def stop_if_idle(self) -> bool:
        """Stop the runner container when no Code node ran for CODE_RUNNER_IDLE_MINUTES."""
        if self._active or not self._may_be_running:
            return False
        if time.monotonic() - self._last_used < self._settings.CODE_RUNNER_IDLE_MINUTES * 60:
            return False
        async with self._lock:
            if self._active:
                return False
            try:
                async with self._docker_client() as client:
                    res = await client.post(self._container_path("stop"), params={"t": 5})
            except httpx.HTTPError as exc:
                # No Docker proxy (e.g. a development machine with a hand-started runner): nothing to stop.
                if not self._proxy_warned:
                    logger.warning("Could not stop the idle code runner: the Docker proxy is not reachable (%s)",
                                   type(exc).__name__)
                    self._proxy_warned = True
                self._may_be_running = False
                return False
            if res.status_code == 204:
                logger.info("Stopped the idle code runner")
                self._may_be_running = False
                return True
            if res.status_code in (304, 404):  # 304: already stopped; 404: no such container
                self._may_be_running = False
            else:
                logger.warning("Could not stop the idle code runner: HTTP %s", res.status_code)
            return False

    def start_idle_reaper(self, interval: float = 30.0) -> None:
        if self._reaper is not None:
            return
        self._reaper = asyncio.create_task(self._reap(interval), name="code-runner-idle-reaper")

    async def _reap(self, interval: float) -> None:
        while True:
            await asyncio.sleep(interval)
            try:
                await self.stop_if_idle()
            except asyncio.CancelledError:
                raise
            except Exception:  # never let the reaper die
                logger.exception("Code runner idle check failed")

    async def aclose(self) -> None:
        if self._reaper is not None:
            self._reaper.cancel()
            try:
                await self._reaper
            except (asyncio.CancelledError, Exception):
                pass
            self._reaper = None

    # ------------------------------------------------------------------ run
    async def run(self, code: str, context: Dict[str, Any], timeout_seconds: float) -> Dict[str, Any]:
        """Run ``code`` with ``context`` in the sandbox; returns the runner's JSON result."""
        self._active += 1
        self._last_used = time.monotonic()
        self._may_be_running = True
        try:
            await self.ensure_running()
            payload = {"code": code, "context": context, "timeout_seconds": timeout_seconds}
            # The runner enforces the wall-clock limit itself; this only guards against a hung connection.
            async with self._runner_client(timeout_seconds + 30) as client:
                try:
                    res = await client.post("/run", json=payload)
                except httpx.HTTPError as exc:
                    raise NodeExecutionError(
                        ErrorCategory.PROVIDER_ERROR, "The connection to the code runner failed.", retryable=True,
                        technical_detail=f"{type(exc).__name__}: {str(exc)[:200]}",
                        suggestion="Check `docker compose logs code-runner`.") from exc
            if res.status_code == 503:
                raise NodeExecutionError(ErrorCategory.RATE_LIMIT,
                                         "The code runner is busy with other runs.", retryable=True,
                                         suggestion="Retry in a moment, or raise RUNNER_MAX_CONCURRENCY.")
            if res.status_code != 200:
                raise NodeExecutionError(ErrorCategory.PROVIDER_ERROR,
                                         f"The code runner returned HTTP {res.status_code}.",
                                         technical_detail=res.text[:300])
            try:
                body = res.json()
            except ValueError as exc:
                raise NodeExecutionError(ErrorCategory.PROVIDER_ERROR,
                                         "The code runner returned an invalid response.") from exc
            if not isinstance(body, dict) or "ok" not in body:
                raise NodeExecutionError(ErrorCategory.PROVIDER_ERROR,
                                         "The code runner returned an invalid response.")
            return body
        finally:
            self._active -= 1
            self._last_used = time.monotonic()


_client: Optional[CodeRunnerClient] = None


def get_code_runner() -> CodeRunnerClient:
    global _client
    if _client is None:
        _client = CodeRunnerClient()
    return _client


def set_code_runner(client: Optional[CodeRunnerClient]) -> None:
    """Replace the process-wide client (tests)."""
    global _client
    _client = client

"""In-process asyncio execution manager.

Executions run as background tasks inside the API process. All state is
persisted by the runner, so a restart never loses history: on startup,
runs that were still ``pending``/``running`` are marked failed
("interrupted by restart"). ``paused`` runs (waiting for a Human Approval or a
Wait timer) survive restarts; a decision recorded but not yet applied when the
process stopped is applied on startup (``resume_decided``), and the timer loop
(``start_timer_loop``) resumes runs whose wait is due, including waits that fell
due while the server was down.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, UTC
from typing import Dict, Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.errors import ErrorCategory, NodeError
from app.db.models import Approval, Execution, NodeExecution, WaitTimer
from app.engine.contracts import WorkflowStatus
from app.engine.runner import WorkflowRunner
from app.services.execution_store import ExecutionStore

logger = logging.getLogger(__name__)


class ExecutionManager:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], runner: Optional[WorkflowRunner] = None) -> None:
        self._sm = sessionmaker
        self._runner = runner or WorkflowRunner(sessionmaker)
        self._tasks: Dict[str, asyncio.Task[None]] = {}
        self._cancel: Dict[str, asyncio.Event] = {}
        self._store = ExecutionStore(sessionmaker)
        self._timer_task: Optional[asyncio.Task[None]] = None

    def start(self, execution_id: str) -> asyncio.Task[None]:
        return self._spawn(execution_id, self._runner.run)

    def resume(self, execution_id: str) -> asyncio.Task[None]:
        """Continue a paused execution whose approval was just decided (same execution id)."""
        return self._spawn(execution_id, self._runner.resume)

    def _spawn(self, execution_id: str, target) -> asyncio.Task[None]:  # noqa: ANN001
        event = asyncio.Event()
        self._cancel[execution_id] = event
        task = asyncio.create_task(target(execution_id, event), name=f"execution:{execution_id}")
        self._tasks[execution_id] = task
        task.add_done_callback(lambda _t: self._cleanup(execution_id))
        return task

    def _cleanup(self, execution_id: str) -> None:
        self._tasks.pop(execution_id, None)
        self._cancel.pop(execution_id, None)

    async def run_and_wait(self, execution_id: str, timeout: float) -> bool:
        """Start and wait up to ``timeout`` seconds. Returns True if the run finished."""
        task = self.start(execution_id)
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
            return True
        except TimeoutError:
            return False

    def is_active(self, execution_id: str) -> bool:
        return execution_id in self._tasks

    async def cancel(self, execution_id: str) -> bool:
        """Request cancellation. Returns False if the execution is not running in this process."""
        event = self._cancel.get(execution_id)
        if event is None:
            return False
        event.set()
        return True

    async def reconcile_interrupted(self) -> int:
        """Mark executions left pending/running by a previous process as failed."""
        now = datetime.now(UTC)
        error = NodeError(
            category=ErrorCategory.ENGINE_ERROR,
            message="Execution was interrupted by a server restart before it finished.",
            suggestion="Re-run the workflow. Automatic resume is not supported yet.",
        ).model_dump(mode="json")
        async with self._sm() as session:
            rows = await session.execute(
                select(Execution.id).where(Execution.status.in_([WorkflowStatus.PENDING.value,
                                                                  WorkflowStatus.RUNNING.value]))
            )
            ids = [i for i in rows.scalars() if i not in self._tasks]
            if not ids:
                return 0
            await session.execute(update(Execution).where(Execution.id.in_(ids))
                                  .values(status=WorkflowStatus.FAILED.value, error=error, finished_at=now))
            await session.execute(update(NodeExecution)
                                  .where(NodeExecution.execution_id.in_(ids), NodeExecution.status == "running")
                                  .values(status="failed", error=error, finished_at=now))
            await session.execute(update(NodeExecution)
                                  .where(NodeExecution.execution_id.in_(ids), NodeExecution.status == "pending")
                                  .values(status="skipped", finished_at=now,
                                          node_metadata={"skip_reason": "interrupted by restart"}))
            await session.commit()
        logger.warning("Marked %d interrupted execution(s) as failed", len(ids))
        return len(ids)

    async def resume_decided(self) -> int:
        """Resume paused executions whose approval was decided before the previous process stopped."""
        async with self._sm() as session:
            rows = await session.execute(
                select(Execution.id).join(Approval, Approval.execution_id == Execution.id)
                .where(Execution.status == WorkflowStatus.PAUSED.value,
                       Approval.status.in_(["approved", "rejected"])).distinct())
            ids = [i for i in rows.scalars() if i not in self._tasks]
            # A Wait timer claimed ('fired') just before the previous process stopped was never applied.
            fired = await session.execute(
                select(Execution.id).join(WaitTimer, WaitTimer.execution_id == Execution.id)
                .join(NodeExecution, (NodeExecution.execution_id == WaitTimer.execution_id)
                      & (NodeExecution.node_id == WaitTimer.node_id))
                .where(Execution.status == WorkflowStatus.PAUSED.value, WaitTimer.status == "fired",
                       NodeExecution.status == "waiting").distinct())
            ids += [i for i in fired.scalars() if i not in self._tasks and i not in ids]
        for execution_id in ids:
            self.resume(execution_id)
        if ids:
            logger.info("Resuming %d paused execution(s) with a recorded decision", len(ids))
        return len(ids)

    # ------------------------------------------------------------------ Wait timers
    async def resume_due_timers(self) -> int:
        """Claim every due Wait timer of a paused execution and resume that execution (exactly once each)."""
        claimed = await self._store.claim_due_timers(datetime.now(UTC))
        started = 0
        for execution_id in claimed:
            if execution_id in self._tasks:
                continue
            self.resume(execution_id)
            started += 1
        if started:
            logger.info("Resuming %d execution(s) whose wait finished", started)
        return started

    def start_timer_loop(self, interval: float) -> None:
        """Poll for due Wait timers every ``interval`` seconds until shutdown."""
        if self._timer_task is not None:
            return
        self._timer_task = asyncio.create_task(self._timer_loop(max(0.2, interval)), name="wait-timers")

    async def _timer_loop(self, interval: float) -> None:
        while True:
            try:
                await self.resume_due_timers()
            except asyncio.CancelledError:
                raise
            except Exception:  # keep polling: a transient DB error must not stop every pending wait
                logger.exception("Wait timer poll failed")
            await asyncio.sleep(interval)

    async def shutdown(self, timeout: float = 5.0) -> None:
        if self._timer_task is not None:
            self._timer_task.cancel()
            try:
                await self._timer_task
            except (asyncio.CancelledError, Exception):
                pass
            self._timer_task = None
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=timeout)

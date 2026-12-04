"""Persistence for executions. Each call uses a short-lived session so SQLite locks stay brief."""

from __future__ import annotations

from datetime import datetime, UTC
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import (
    AiUsageRecord,
    Approval,
    Execution,
    ExecutionLog,
    NodeExecution,
    WaitTimer,
    WorkflowVersion,
)
from app.engine.contracts import LogEntry
from app.engine.redaction import storable


def utcnow() -> datetime:
    return datetime.now(UTC)


class ExecutionStore:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sm = sessionmaker

    async def load(self, execution_id: str) -> Tuple[Optional[Execution], Optional[Dict[str, Any]]]:
        async with self._sm() as session:
            execution = await session.get(Execution, execution_id)
            if execution is None:
                return None, None
            row = await session.execute(
                select(WorkflowVersion.definition).where(
                    WorkflowVersion.workflow_id == execution.workflow_id,
                    WorkflowVersion.version == execution.workflow_version,
                )
            )
            return execution, row.scalar_one_or_none()

    async def update_execution(self, execution_id: str, **fields: Any) -> None:
        for key in ("input", "output", "error"):
            if key in fields and fields[key] is not None:
                fields[key] = storable(fields[key])
        async with self._sm() as session:
            await session.execute(update(Execution).where(Execution.id == execution_id).values(**fields))
            await session.commit()

    async def init_nodes(self, execution_id: str, nodes: Iterable[Tuple[str, str, str, int]]) -> None:
        async with self._sm() as session:
            for node_id, operation, label, position in nodes:
                session.add(NodeExecution(execution_id=execution_id, node_id=node_id, operation=operation,
                                          label=label, position=position, status="pending"))
            await session.commit()

    async def update_node(self, execution_id: str, node_id: str, **fields: Any) -> None:
        for key in ("inputs", "output", "error", "node_metadata", "route"):
            if key in fields and fields[key] is not None:
                fields[key] = storable(fields[key])
        async with self._sm() as session:
            await session.execute(
                update(NodeExecution)
                .where(NodeExecution.execution_id == execution_id, NodeExecution.node_id == node_id)
                .values(**fields)
            )
            await session.commit()

    async def node_rows(self, execution_id: str) -> Dict[str, NodeExecution]:
        """Persisted node rows of an execution, keyed by node id (used to resume a paused run)."""
        async with self._sm() as session:
            rows = await session.execute(select(NodeExecution).where(NodeExecution.execution_id == execution_id))
            return {r.node_id: r for r in rows.scalars()}

    async def create_approval(self, execution: Execution, node_id: str, request: Dict[str, Any]) -> str:
        async with self._sm() as session:
            approval = Approval(execution_id=execution.id, workflow_id=execution.workflow_id,
                                user_id=execution.user_id, node_id=node_id, status="pending",
                                title=str(request.get("title") or "Approval required")[:255],
                                description=str(request.get("description") or ""),
                                data=storable(request.get("data")))
            session.add(approval)
            await session.commit()
            return approval.id

    async def decided_approval(self, execution_id: str) -> Optional[Approval]:
        """The approved/rejected request of a paused execution that has not been applied yet."""
        async with self._sm() as session:
            rows = await session.execute(
                select(Approval).join(NodeExecution, (NodeExecution.execution_id == Approval.execution_id)
                                      & (NodeExecution.node_id == Approval.node_id))
                .where(Approval.execution_id == execution_id, Approval.status.in_(["approved", "rejected"]),
                       NodeExecution.status == "waiting")
                .order_by(Approval.decided_at))
            return rows.scalars().first()

    # ------------------------------------------------------------------ Wait timers
    async def create_wait_timer(self, execution: Execution, node_id: str, resume_at: datetime, data: Any,
                                details: Dict[str, Any]) -> str:
        async with self._sm() as session:
            timer = WaitTimer(execution_id=execution.id, workflow_id=execution.workflow_id,
                              user_id=execution.user_id, node_id=node_id, status="pending", resume_at=resume_at,
                              data=storable(data), details=storable(details))
            session.add(timer)
            await session.commit()
            return timer.id

    async def claim_due_timers(self, now: datetime, limit: int = 50) -> List[str]:
        """Mark due pending timers of paused executions 'fired' and return their execution ids.

        The conditional UPDATE (``status == 'pending'``) means each timer is claimed by exactly one caller.
        """
        claimed: List[str] = []
        async with self._sm() as session:
            rows = await session.execute(
                select(WaitTimer.id, WaitTimer.execution_id)
                .join(Execution, Execution.id == WaitTimer.execution_id)
                .where(WaitTimer.status == "pending", WaitTimer.resume_at <= now,
                       Execution.status == "paused")
                .order_by(WaitTimer.resume_at).limit(limit))
            for timer_id, execution_id in rows.all():
                result = await session.execute(
                    update(WaitTimer).where(WaitTimer.id == timer_id, WaitTimer.status == "pending")
                    .values(status="fired", fired_at=now))
                if result.rowcount == 1:
                    claimed.append(execution_id)
            await session.commit()
        return claimed

    async def fired_wait_timer(self, execution_id: str) -> Optional[WaitTimer]:
        """The fired timer of a paused execution whose node is still waiting (not applied yet)."""
        async with self._sm() as session:
            rows = await session.execute(
                select(WaitTimer).join(NodeExecution, (NodeExecution.execution_id == WaitTimer.execution_id)
                                       & (NodeExecution.node_id == WaitTimer.node_id))
                .where(WaitTimer.execution_id == execution_id, WaitTimer.status == "fired",
                       NodeExecution.status == "waiting")
                .order_by(WaitTimer.fired_at))
            return rows.scalars().first()

    async def skip_pending_nodes(self, execution_id: str, reason: str) -> None:
        async with self._sm() as session:
            await session.execute(
                update(NodeExecution)
                .where(NodeExecution.execution_id == execution_id,
                       NodeExecution.status.in_(["pending", "running", "waiting"]))
                .values(status="skipped", node_metadata={"skip_reason": reason}, finished_at=utcnow())
            )
            await session.commit()

    async def add_logs(self, execution_id: str, entries: List[LogEntry]) -> None:
        if not entries:
            return
        async with self._sm() as session:
            for e in entries:
                session.add(ExecutionLog(execution_id=execution_id, node_id=e.node_id, level=e.level,
                                         message=e.message[:4000], data=storable(e.data) if e.data else None,
                                         ts=e.ts))
            await session.commit()

    async def add_ai_usage(self, execution_id: str, user_id: str, workflow_id: str, node_id: str,
                           record: Dict[str, Any]) -> None:
        """Persist one model call's provider-reported usage, tied to the execution, node and user."""
        allowed = {"operation", "provider", "model", "credential_source", "status", "error_category",
                   "fallback_used", "input_tokens", "output_tokens", "total_tokens", "duration_ms"}
        async with self._sm() as session:
            session.add(AiUsageRecord(execution_id=execution_id, user_id=user_id, workflow_id=workflow_id,
                                      node_id=node_id, **{k: v for k, v in record.items() if k in allowed}))
            await session.commit()

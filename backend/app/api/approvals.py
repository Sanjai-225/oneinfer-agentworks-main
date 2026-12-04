"""Human Approval requests: list them and approve or reject one, which resumes the same execution."""

from datetime import datetime, UTC
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_manager
from app.api.views import approval_out
from app.db.models import Approval, Execution, User
from app.db.session import get_session
from app.engine.contracts import WorkflowStatus
from app.engine.worker import ExecutionManager
from app.schemas.api import ApprovalDecision, ApprovalOut

router = APIRouter(prefix="/api/approvals", tags=["Approvals"])


@router.get("", response_model=List[ApprovalOut])
async def list_approvals(status: Optional[str] = Query("pending", description="pending, approved, rejected, "
                                                                            "cancelled, or 'all'"),
                         workflow_id: Optional[str] = Query(None),
                         limit: int = Query(50, ge=1, le=200),
                         user: User = Depends(get_current_user),
                         session: AsyncSession = Depends(get_session)) -> List[ApprovalOut]:
    query = select(Approval).where(Approval.user_id == user.id)
    if status and status != "all":
        query = query.where(Approval.status == status)
    if workflow_id:
        query = query.where(Approval.workflow_id == workflow_id)
    rows = await session.execute(query.order_by(Approval.created_at.desc()).limit(limit))
    return [approval_out(a) for a in rows.scalars()]


async def _decide(approval_id: str, decision: Literal["approved", "rejected"], payload: ApprovalDecision,
                  user: User, session: AsyncSession, manager: ExecutionManager) -> ApprovalOut:
    approval = (await session.execute(select(Approval).where(Approval.id == approval_id,
                                                             Approval.user_id == user.id))).scalar_one_or_none()
    if approval is None:
        raise HTTPException(status_code=404, detail="Approval request not found.")
    execution = await session.get(Execution, approval.execution_id)
    if execution is None or execution.status != WorkflowStatus.PAUSED.value:
        raise HTTPException(status_code=409, detail="This run is no longer waiting for approval.")
    # Conditional update: exactly one decision wins, so the run is resumed exactly once.
    comment = (payload.comment or "").strip() or None
    result = await session.execute(
        update(Approval).where(Approval.id == approval_id, Approval.status == "pending")
        .values(status=decision, comment=comment, decided_by=user.email, decided_at=datetime.now(UTC)))
    if result.rowcount != 1:
        await session.rollback()
        raise HTTPException(status_code=409, detail="This request was already decided or cancelled.")
    await session.commit()
    await session.refresh(approval)
    manager.resume(approval.execution_id)
    return approval_out(approval)


@router.post("/{approval_id}/approve", response_model=ApprovalOut)
async def approve(approval_id: str, payload: Optional[ApprovalDecision] = None,
                  user: User = Depends(get_current_user), session: AsyncSession = Depends(get_session),
                  manager: ExecutionManager = Depends(get_manager)) -> ApprovalOut:
    """Approve the request; the paused run continues on the node's 'approved' output."""
    return await _decide(approval_id, "approved", payload or ApprovalDecision(), user, session, manager)


@router.post("/{approval_id}/reject", response_model=ApprovalOut)
async def reject(approval_id: str, payload: Optional[ApprovalDecision] = None,
                 user: User = Depends(get_current_user), session: AsyncSession = Depends(get_session),
                 manager: ExecutionManager = Depends(get_manager)) -> ApprovalOut:
    """Reject the request; the run continues on 'rejected' (or fails, if the node is set to fail)."""
    return await _decide(approval_id, "rejected", payload or ApprovalDecision(), user, session, manager)

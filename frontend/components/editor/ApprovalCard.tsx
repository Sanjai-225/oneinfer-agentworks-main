'use client';

/* Human Approval request card: shows what the reviewer must check and records the decision on the backend.
 * The decision resumes the same execution; status updates come only from backend polling. */

import { useState } from 'react';
import { Check, Loader2, UserCheck, X } from 'lucide-react';

import { DataViewer } from '@/components/editor/data/DataViewer';
import { useEditorStore } from '@/store/editorStore';
import type { ApprovalInfo } from '@/types/workflow';

const NO_CANVAS = 'nodrag nopan nowheel';

export function ApprovalCard({ approval, compact = false }: { approval: ApprovalInfo; compact?: boolean }) {
  const decide = useEditorStore((s) => s.decideApproval);
  const [comment, setComment] = useState('');
  const [pending, setPending] = useState<null | 'approve' | 'reject'>(null);

  const submit = async (decision: 'approve' | 'reject') => {
    if (pending) return;
    setPending(decision);
    try {
      await decide(decision, comment);
    } finally {
      setPending(null);
    }
  };

  if (approval.status !== 'pending') {
    const label = { approved: 'Approved', rejected: 'Rejected', cancelled: 'Cancelled', pending: 'Pending' }[approval.status];
    return (
      <div className="rounded-lg border border-[var(--border)] px-2.5 py-2 text-[11px] text-[var(--text-secondary)]" data-testid="approval-decided">
        <b className="text-[var(--text-primary)]">{label}</b>
        {approval.decided_by ? ` by ${approval.decided_by}` : ''}
        {approval.comment ? ` — “${approval.comment}”` : ''}
      </div>
    );
  }

  return (
    <div
      className={`${NO_CANVAS} space-y-2 rounded-xl border p-2.5`}
      style={{ borderColor: 'color-mix(in srgb, var(--warning) 40%, transparent)', background: 'color-mix(in srgb, var(--warning) 8%, transparent)' }}
      onClick={(e) => e.stopPropagation()}
      data-testid="approval-card"
    >
      <p className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-[var(--warning)]">
        <UserCheck size={12} /> Approval needed
      </p>
      <p className="text-[13px] font-semibold text-[var(--text-primary)]">{approval.title}</p>
      {approval.description && !compact && <p className="whitespace-pre-wrap text-xs text-[var(--text-secondary)]">{approval.description}</p>}
      {!compact && approval.data !== null && approval.data !== undefined && (
        <div className="max-h-56 overflow-auto rounded-md" style={{ background: 'var(--surface-sunken)' }}>
          <DataViewer value={approval.data} />
        </div>
      )}
      {!compact && (
        <textarea aria-label="Approval comment" className="field text-xs" rows={2} placeholder="Comment (optional)" value={comment} onChange={(e) => setComment(e.target.value)} />
      )}
      <div className="flex gap-2">
        <button type="button" className="btn-primary flex-1 justify-center py-1.5 text-xs" disabled={!!pending} onClick={() => void submit('approve')} data-testid="approval-approve">
          {pending === 'approve' ? <Loader2 size={13} className="animate-spin" /> : <Check size={13} />} Approve
        </button>
        <button type="button" className="btn-danger flex-1 justify-center py-1.5 text-xs" disabled={!!pending} onClick={() => void submit('reject')} data-testid="approval-reject">
          {pending === 'reject' ? <Loader2 size={13} className="animate-spin" /> : <X size={13} />} Reject
        </button>
      </div>
    </div>
  );
}

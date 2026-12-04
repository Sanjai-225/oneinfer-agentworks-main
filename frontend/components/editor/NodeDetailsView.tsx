'use client';

/* Expanded node view (n8n-style): Input | Parameters | Output.
 *
 * Left: outputs of the upstream nodes — real values from the current execution when the node succeeded,
 * otherwise the backend-inferred field skeleton, clearly labelled "not run yet". Fields drag into the
 * parameters in the centre as {{nodes.<id>.output.<path>}} references, which the backend resolves when the
 * workflow runs. Right: this node's own result from the current execution. Nothing is simulated. */

import { useEffect, useMemo, useState } from 'react';
import { ArrowDownToLine, ChevronDown, ChevronRight, Loader2 } from 'lucide-react';

import { ApprovalCard } from '@/components/editor/ApprovalCard';
import { DataViewer } from '@/components/editor/data/DataViewer';
import NodeConfigPanel, { useInferredOutputFields } from '@/components/editor/NodeConfigPanel';
import { NodeIconTile } from '@/lib/icons';
import { skeletonFromPaths } from '@/lib/dataView';
import { NODE_STATUS_STYLE } from '@/lib/status';
import { ancestorsOf } from '@/lib/workflowMapping';
import { useEditorStore } from '@/store/editorStore';
import type { InferredOutputFields, NodeExecution } from '@/types/workflow';

export default function NodeDetailsView() {
  const nodeId = useEditorStore((s) => s.detailsNodeId);
  const exists = useEditorStore((s) => s.nodes.some((n) => n.id === s.detailsNodeId));
  const close = useEditorStore((s) => s.openNodeDetails);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && close(null);
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [close]);

  if (!nodeId || !exists) return null;
  return (
    <div className="fixed inset-0 z-40 flex items-stretch justify-center bg-[var(--overlay)] p-2 backdrop-blur-sm sm:p-4" onMouseDown={() => close(null)} data-testid="node-details">
      <div
        className="glass-strong animate-fade-up grid w-full max-w-[1500px] grid-cols-1 overflow-hidden rounded-2xl lg:grid-cols-[minmax(0,1fr)_minmax(360px,440px)_minmax(0,1fr)]"
        onMouseDown={(e) => e.stopPropagation()}
        role="dialog"
        aria-label="Node details"
      >
        <section className="flex min-h-0 flex-col border-b border-[var(--border)] lg:border-b-0 lg:border-r" aria-label="Input data">
          <ColumnTitle title="Input" hint="Drag a field into a parameter" />
          <div className="min-h-0 flex-1 overflow-y-auto p-3">
            <InputPanel nodeId={nodeId} />
          </div>
        </section>
        <section className="flex max-h-[70vh] min-h-0 flex-col border-b border-[var(--border)] lg:max-h-none lg:border-b-0 lg:border-r" aria-label="Parameters">
          <NodeConfigPanel variant="details" />
        </section>
        <section className="flex min-h-0 flex-col" aria-label="Output data">
          <ColumnTitle title="Output" hint="From the current execution" />
          <div className="min-h-0 flex-1 overflow-y-auto p-3">
            <OutputPanel nodeId={nodeId} />
          </div>
        </section>
      </div>
    </div>
  );
}

function ColumnTitle({ title, hint }: { title: string; hint: string }) {
  return (
    <div className="flex items-baseline justify-between border-b border-[var(--border)] px-3 py-2.5">
      <p className="text-[11px] font-semibold uppercase tracking-[0.1em] text-[var(--text-secondary)]">{title}</p>
      <p className="text-[10px] text-[var(--text-muted)]">{hint}</p>
    </div>
  );
}

function Empty({ children }: { children: React.ReactNode }) {
  return <p className="rounded-lg border border-dashed border-[var(--border)] p-3 text-[11px] text-[var(--text-muted)]">{children}</p>;
}

/* ------------------------------------------------------------------ input */
export function InputPanel({ nodeId }: { nodeId: string }) {
  const nodes = useEditorStore((s) => s.nodes);
  const edges = useEditorStore((s) => s.edges);
  const execution = useEditorStore((s) => s.execution);
  const definition = useEditorStore((s) => {
    const op = s.nodes.find((n) => n.id === nodeId)?.data.node.operation;
    return op ? s.registryByOp[op] : undefined;
  });
  const { fields, loading, error } = useInferredOutputFields();

  const parents = useMemo(() => new Set(edges.filter((e) => e.target === nodeId).map((e) => e.source)), [edges, nodeId]);
  const upstream = useMemo(() => ancestorsOf(nodeId, edges), [nodeId, edges]);
  // Direct parents first, then the other ancestors, both in canvas order.
  const ordered = useMemo(() => {
    const inUp = nodes.filter((n) => upstream.includes(n.id));
    return [...inUp.filter((n) => parents.has(n.id)), ...inUp.filter((n) => !parents.has(n.id))];
  }, [nodes, upstream, parents]);

  if (definition?.is_trigger) return <Empty>Triggers start the workflow, so they have no input. Their output is shown on the right after a run.</Empty>;
  if (!ordered.length) return <Empty>This node has no input yet. Connect an upstream node to map its data here.</Empty>;
  return (
    <div className="space-y-2">
      {error && <p className="text-[10px] text-[var(--warning)]">Expected fields unavailable: {error}</p>}
      {ordered.map((n) => (
        <SourceNode
          key={n.id}
          nodeId={n.id}
          label={n.data.node.label}
          operation={n.data.node.operation}
          direct={parents.has(n.id)}
          run={execution?.nodes.find((r) => r.node_id === n.id)}
          inferred={fields[n.id]}
          inferring={loading}
        />
      ))}
      <p className="pt-1 text-[10px] text-[var(--text-muted)]">
        Only nodes that run before this one can be referenced. You can also type <code>{'{{trigger.<field>}}'}</code> or <code>{'{{input.<field>}}'}</code>.
      </p>
    </div>
  );
}

function SourceNode({
  nodeId,
  label,
  operation,
  direct,
  run,
  inferred,
  inferring,
}: {
  nodeId: string;
  label: string;
  operation: string | null | undefined;
  direct: boolean;
  run?: NodeExecution;
  inferred?: InferredOutputFields;
  inferring: boolean;
}) {
  const [open, setOpen] = useState(direct);
  const status = run?.status;
  const real = status === 'success';
  const skeleton = useMemo(() => skeletonFromPaths((inferred?.fields || []).map((f) => f.path)), [inferred]);
  const hasExpected = !!inferred?.fields.length;
  return (
    <div className="rounded-xl border border-[var(--border)]" data-testid={`input-source-${nodeId}`}>
      <button type="button" className="flex w-full items-center gap-2 px-2.5 py-2 text-left" onClick={() => setOpen(!open)} aria-expanded={open}>
        {open ? <ChevronDown size={13} className="text-[var(--text-muted)]" /> : <ChevronRight size={13} className="text-[var(--text-muted)]" />}
        <NodeIconTile operation={operation} size={22} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-xs font-semibold text-[var(--text-primary)]">{label}</span>
          <span className="block font-mono text-[10px] text-[var(--text-muted)]">
            {nodeId}
            {direct ? ' · connected' : ' · earlier'}
          </span>
        </span>
        {status && (
          <span className="text-[10px] font-semibold uppercase" style={{ color: NODE_STATUS_STYLE[status].color }}>
            {NODE_STATUS_STYLE[status].label}
          </span>
        )}
      </button>
      {open && (
        <div className="border-t border-[var(--border)]">
          {real ? (
            <DataViewer value={run!.output} nodeId={nodeId} />
          ) : (
            <div className="space-y-1.5 p-2">
              <p className="text-[10px] text-[var(--text-muted)]">
                {status === 'skipped'
                  ? 'Skipped in the current execution (branch not taken). Expected fields:'
                  : status === 'failed'
                    ? 'Failed in the current execution. Expected fields:'
                    : status === 'running' || status === 'pending'
                      ? 'Running… expected fields:'
                      : 'Not run yet. Run the workflow to see real values. Expected fields:'}
              </p>
              {inferring && !inferred ? (
                <p className="flex items-center gap-1.5 text-[10px] text-[var(--text-muted)]">
                  <Loader2 size={11} className="animate-spin" /> Inferring fields…
                </p>
              ) : hasExpected ? (
                <DataViewer value={skeleton} nodeId={nodeId} expected />
              ) : (
                <DataViewer value={null} nodeId={nodeId} expected />
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ output */
export function OutputPanel({ nodeId }: { nodeId: string }) {
  const execution = useEditorStore((s) => s.execution);
  const run = execution?.nodes.find((r) => r.node_id === nodeId);
  if (!execution || !run) {
    return (
      <Empty>
        <ArrowDownToLine size={12} className="mr-1 inline" />
        Run the workflow to see this node&apos;s output. Results come from the backend execution.
      </Empty>
    );
  }
  const st = NODE_STATUS_STYLE[run.status];
  return (
    <div className="space-y-2">
      <p className="text-[11px]">
        <span className="font-semibold" style={{ color: st.color }}>
          {st.label}
        </span>
        <span className="text-[var(--text-muted)]"> · execution {execution.id.slice(0, 12)}…</span>
      </p>
      {(run.status === 'pending' || run.status === 'running') && (
        <p className="flex items-center gap-1.5 text-[11px] text-[var(--text-muted)]">
          <Loader2 size={12} className="animate-spin" /> {run.status === 'running' ? 'Running…' : 'Waiting for earlier nodes…'}
        </p>
      )}
      {run.status === 'waiting' && execution.approval && <ApprovalCard approval={execution.approval} />}
      {run.status === 'skipped' && <Empty>Skipped: {String((run.metadata as any)?.skip_reason || 'the branch leading here was not taken.')}</Empty>}
      {run.status === 'failed' && run.error && (
        <div className="rounded-lg p-2 text-[11px]" style={{ background: 'var(--error-light)', color: 'var(--danger)' }} data-testid="output-error">
          <b>{run.error.category}</b>: {run.error.message}
          {run.error.suggestion && <span className="mt-1 block text-[var(--text-secondary)]">→ {run.error.suggestion}</span>}
        </div>
      )}
      {run.status === 'success' && (
        <div className="rounded-xl border border-[var(--border)]">
          <DataViewer value={run.output} />
        </div>
      )}
    </div>
  );
}

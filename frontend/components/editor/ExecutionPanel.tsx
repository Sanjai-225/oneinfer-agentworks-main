'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronUp,
  CircleAlert,
  FileOutput,
  GripHorizontal,
  History as HistoryIcon,
  Loader2,
  Minus,
  Pause,
  Radio,
  Timer,
  X,
} from 'lucide-react';

import { ApprovalCard } from '@/components/editor/ApprovalCard';
import { DataViewer } from '@/components/editor/data/DataViewer';
import { EXECUTION_STATUS_STYLE, NODE_STATUS_STYLE, formatDuration } from '@/lib/status';
import { useEditorStore, type BottomTab } from '@/store/editorStore';
import type { ExecutionDetail, NodeExecution, ValidationIssue, WaitInfo } from '@/types/workflow';

function Json({ value }: { value: unknown }) {
  if (value === undefined || value === null) return <p className="text-[11px] text-[var(--text-muted)]">—</p>;
  return (
    <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-all rounded-lg p-2 font-mono text-[10.5px] text-[var(--text-secondary)]" style={{ background: 'var(--surface-sunken)' }}>
      {typeof value === 'string' ? value : JSON.stringify(value, null, 2)}
    </pre>
  );
}

/** Node data in the JSON / Table / Schema viewer; `nodeId` makes output fields draggable into parameters. */
function Data({ value, nodeId }: { value: unknown; nodeId?: string }) {
  if (value === undefined || value === null) return <p className="text-[11px] text-[var(--text-muted)]">—</p>;
  if (typeof value === 'string') return <Json value={value} />;
  return (
    <div className="max-h-64 overflow-auto rounded-lg" style={{ background: 'var(--surface-sunken)' }}>
      <DataViewer value={value} nodeId={nodeId} expandDepth={1} />
    </div>
  );
}

function StatusDot({ color }: { color: string }) {
  return <span className="inline-block h-2 w-2 flex-shrink-0 rounded-full" style={{ background: color }} />;
}

type DetailTab = 'output' | 'input' | 'error' | 'logs' | 'ai' | 'iterations';

/** AI summary/trace for ai.generate / ai.agent (from metadata on success, error.details on failure). */
export function aiInfo(node: NodeExecution): { summary: any; trace: any[]; calls: any[] } | null {
  const meta = node.metadata || {};
  const details = node.error?.details || {};
  const summary = meta.ai || details.ai;
  const trace = meta.agent_trace || details.agent_trace || meta.trace || details.trace || [];
  const calls = meta.model_calls || details.model_calls || [];
  if (!summary && !trace.length && !calls.length) return null;
  return { summary, trace, calls };
}

export function AgentTrace({ node }: { node: NodeExecution }) {
  const info = aiInfo(node);
  if (!info) return <p className="text-[11px] text-[var(--text-muted)]">No AI activity recorded.</p>;
  const { summary, trace, calls } = info;
  const usage = summary?.usage || {};
  const toolCalls = trace.filter((t: any) => t.type === 'tool_call');
  const iterations = trace.filter((t: any) => t.type === 'model_call').length;
  return (
    <div className="space-y-2 text-[11px]" data-testid="agent-trace">
      {summary && (
        <div className="grid grid-cols-2 gap-x-4 gap-y-0.5 text-[var(--text-secondary)]">
          <span>Requested: <b>{summary.requested?.provider}/{summary.requested?.model}</b></span>
          <span>Used: <b>{summary.provider}/{summary.model}</b> ({summary.credential_source} key)</span>
          <span>Fallback: {summary.fallback_used ? <b className="text-[var(--warning)]">used</b> : summary.fallback_configured ? 'configured, not used' : 'none'}</span>
          <span>Model calls: {calls.length}{iterations ? ` · agent iterations: ${iterations}` : ''}</span>
          <span>Tokens: {usage.total_tokens ?? 'not reported'}{usage.input_tokens != null ? ` (in ${usage.input_tokens} / out ${usage.output_tokens})` : ''}</span>
          {summary.fallback_reason && <span className="col-span-2 text-[var(--warning)]">Fallback reason: {summary.fallback_reason}</span>}
        </div>
      )}
      {toolCalls.length > 0 && (
        <table className="w-full text-left text-[10.5px]">
          <thead className="text-[var(--text-muted)]">
            <tr><th>#</th><th>Tool</th><th>Status</th><th>Arguments (redacted)</th><th>Result / reason</th><th>ms</th></tr>
          </thead>
          <tbody>
            {toolCalls.map((t: any, i: number) => (
              <tr key={i} className="align-top">
                <td>{i + 1}</td>
                <td className="font-mono">{t.tool}</td>
                <td className={t.status === 'success' ? 'text-[var(--success)]' : 'text-[var(--danger)]'}>{t.status}</td>
                <td className="max-w-[220px] break-all font-mono">{JSON.stringify(t.args ?? {})}</td>
                <td className="max-w-[260px] break-all">{t.result_summary || t.reason || ''}</td>
                <td>{t.duration_ms ?? ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {calls.length > 0 && (
        <details>
          <summary className="cursor-pointer text-[var(--text-muted)]">Model calls ({calls.length})</summary>
          <Json value={calls} />
        </details>
      )}
      <p className="text-[10px] text-[var(--text-muted)]">Only tool calls, results and final outputs are recorded; model reasoning is never stored.</p>
    </div>
  );
}

export function LoopIterations({ node }: { node: NodeExecution }) {
  const meta = node.metadata || {};
  if (meta.loop && node.output) {
    const out = node.output;
    return (
      <div className="space-y-1 text-[11px]" data-testid="loop-iterations">
        <p className="text-[var(--text-secondary)]">{out.count} item(s): {out.succeeded} succeeded, {out.failed} failed.</p>
        {(out.errors || []).map((e: any) => (
          <p key={e.index} className="text-[var(--danger)]">Item {e.index} failed at {e.node_id}: {e.message}</p>
        ))}
        <Json value={out.results} />
      </div>
    );
  }
  const iterations: any[] = meta.iterations || [];
  return (
    <div className="space-y-1 text-[11px]" data-testid="loop-iterations">
      <p className="text-[var(--text-secondary)]">Ran in {meta.iteration_count ?? 0} iteration(s) of loop <code>{meta.loop_id}</code>{meta.iterations_truncated ? ' (first 100 shown)' : ''}.</p>
      <ul className="space-y-0.5">
        {iterations.map((it) => (
          <li key={it.index} className="font-mono text-[10.5px]">
            <span className={it.status === 'success' ? 'text-[var(--success)]' : it.status === 'failed' ? 'text-[var(--danger)]' : 'text-[var(--text-muted)]'}>#{it.index} {it.status}</span>{' '}
            {it.error || (it.output_preview !== undefined ? JSON.stringify(it.output_preview).slice(0, 200) : '')}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function NodeDetail({ node, execution }: { node: NodeExecution; execution: ExecutionDetail }) {
  const hasAi = Boolean(aiInfo(node));
  const hasIterations = Boolean(node.metadata?.loop || node.metadata?.iterations);
  const [tab, setTab] = useState<DetailTab>(node.error ? 'error' : hasAi ? 'ai' : 'output');
  const tabs: DetailTab[] = ['output', 'input', 'error', 'logs', ...(hasAi ? (['ai'] as DetailTab[]) : []), ...(hasIterations ? (['iterations'] as DetailTab[]) : [])];
  const logs = execution.logs.filter((l) => l.node_id === node.node_id);
  const style = NODE_STATUS_STYLE[node.status];
  return (
    <div className="flex h-full flex-col">
      <div className="mb-2 flex flex-wrap items-center gap-2 text-xs">
        <StatusDot color={style.color} />
        <span className="font-semibold text-[var(--text-primary)]">{node.label}</span>
        <span className="font-mono text-[10px] text-[var(--text-muted)]">
          {node.node_id} · {node.operation}
        </span>
        <span style={{ color: style.color }}>{style.label}</span>
        <span className="text-[var(--text-muted)]">
          {formatDuration(node.duration_ms)}
          {node.attempts > 1 ? ` · ${node.attempts} attempts` : ''}
          {node.route ? ` · route: ${node.route.join(', ') || 'none'}` : ''}
        </span>
      </div>
      <div className="mb-2 flex gap-1">
        {tabs.map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            className={`rounded-md px-2 py-1 text-[11px] capitalize ${tab === t ? 'text-[var(--text-primary)]' : 'text-[var(--text-muted)]'}`}
            style={tab === t ? { background: 'var(--surface-hover)' } : undefined}
          >
            {t === 'ai' ? 'AI / agent' : t}
            {t === 'error' && node.error ? ' ●' : ''}
            {t === 'logs' ? ` (${logs.length})` : ''}
          </button>
        ))}
      </div>
      <div className="flex-1 overflow-auto">
        {tab === 'output' && (node.status === 'skipped' ? <p className="text-[11px] text-[var(--text-muted)]">Skipped: {node.metadata?.skip_reason || 'not executed'}.</p> : <Data value={node.output} nodeId={node.status === 'success' ? node.node_id : undefined} />)}
        {tab === 'input' && <Data value={node.inputs} />}
        {tab === 'ai' && <AgentTrace node={node} />}
        {tab === 'iterations' && <LoopIterations node={node} />}
        {tab === 'error' &&
          (node.error ? (
            <div className="space-y-2 text-[11px]" data-testid="node-error">
              <p className="text-[var(--danger)]">
                <b>{node.error.category}</b> — {node.error.message}
              </p>
              {node.error.field && (
                <p className="text-[var(--text-secondary)]">
                  Field: <code>{node.error.field}</code>
                </p>
              )}
              {node.error.suggestion && <p className="text-[var(--text-secondary)]">How to fix: {node.error.suggestion}</p>}
              <p className="text-[var(--text-muted)]">
                Retryable: {node.error.retryable ? 'yes' : 'no'} · Correlation ID: <code>{execution.correlation_id}</code>
              </p>
              {node.error.technical_detail && <Json value={node.error.technical_detail} />}
              {node.error.details && Object.keys(node.error.details).length > 0 && <Json value={node.error.details} />}
            </div>
          ) : (
            <p className="text-[11px] text-[var(--text-muted)]">No error.</p>
          ))}
        {tab === 'logs' && (
          <ul className="space-y-1 font-mono text-[10.5px]">
            {logs.length === 0 && <li className="text-[var(--text-muted)]">No logs.</li>}
            {logs.map((l, i) => (
              <li key={i} className={l.level === 'error' ? 'text-[var(--danger)]' : l.level === 'warning' ? 'text-[var(--warning)]' : 'text-[var(--text-secondary)]'}>
                {new Date(l.ts).toLocaleTimeString()} [{l.level}] {l.message}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

/** Shown while a Wait node has paused the run: when it resumes (the backend's timer resumes it by itself). */
export function WaitBanner({ wait, label }: { wait: WaitInfo; label?: string }) {
  const at = wait.resume_at ? new Date(wait.resume_at) : null;
  return (
    <div className="flex items-center gap-2 rounded-lg px-3 py-2 text-[11px]" style={{ background: 'var(--surface-sunken)' }} data-testid="wait-banner">
      <Timer size={14} className="text-[var(--warning)]" />
      <span className="text-[var(--text-primary)]">
        <span className="font-semibold">{label || 'Wait'}</span> paused this run until{' '}
        <span className="font-semibold">{at ? at.toLocaleString() : 'its resume time'}</span>.
      </span>
      <span className="text-[var(--text-muted)]">It continues automatically, also after a server restart.</span>
    </div>
  );
}

/** Pseudo node id selecting the run's final output in the execution list. */
export const WORKFLOW_OUTPUT = '__workflow_output__';

/** Scroll `container` (only it, never the page or the panel around it) so that `el` is fully visible. */
export function scrollWithin(container: HTMLElement, el: HTMLElement) {
  const c = container.getBoundingClientRect();
  const r = el.getBoundingClientRect();
  let top: number | null = null;
  if (r.top < c.top) top = container.scrollTop - (c.top - r.top) - 8;
  else if (r.bottom > c.bottom) top = container.scrollTop + (r.bottom - c.bottom) + 8;
  if (top !== null) container.scrollTo?.({ top, behavior: 'smooth' });
}

/** Run progress: how many nodes finished, and the share of each outcome (for the segmented bar). */
export function runProgress(nodes: Pick<NodeExecution, 'status'>[]) {
  const count = (s: NodeExecution['status']) => nodes.filter((n) => n.status === s).length;
  const success = count('success');
  const failed = count('failed');
  const skipped = count('skipped');
  const running = count('running') + count('waiting');
  return { total: nodes.length, done: success + failed + skipped, success, failed, skipped, running };
}

/** Step marker on the run timeline: filled when finished, spinning while running, hollow while pending. */
function StepMarker({ status }: { status: NodeExecution['status'] }) {
  const color = NODE_STATUS_STYLE[status].color;
  const base = 'relative z-[1] flex h-5 w-5 flex-shrink-0 items-center justify-center rounded-full transition-all duration-300';
  if (status === 'success')
    return (
      <span className={base} style={{ background: color }}>
        <Check size={11} strokeWidth={3} className="text-white" />
      </span>
    );
  if (status === 'failed')
    return (
      <span className={base} style={{ background: color }}>
        <X size={11} strokeWidth={3} className="text-white" />
      </span>
    );
  if (status === 'running')
    return (
      <span className={`${base} run-step-active`} style={{ background: 'var(--hud-bg)', boxShadow: `0 0 0 2px ${color}` }}>
        <Loader2 size={12} className="animate-spin" style={{ color }} />
      </span>
    );
  if (status === 'waiting')
    return (
      <span className={`${base} run-step-active`} style={{ background: 'var(--hud-bg)', boxShadow: `0 0 0 2px ${color}` }}>
        <Pause size={10} style={{ color }} fill="currentColor" />
      </span>
    );
  if (status === 'skipped')
    return (
      <span className={base} style={{ border: `1.5px dashed ${color}`, background: 'var(--hud-bg)' }}>
        <Minus size={10} style={{ color }} />
      </span>
    );
  return <span className={base} style={{ border: `1.5px solid ${color}`, background: 'var(--hud-bg)' }} />;
}

/**
 * Connector between two steps. Solid once both ran, "flowing" while the next step runs (data moving into it),
 * dashed while the next step is still pending or was skipped.
 */
function StepConnector({ from, to }: { from: NodeExecution['status']; to: NodeExecution['status'] | 'output' }) {
  const flowing = (to === 'running' || to === 'waiting') && from === 'success';
  const reached = to === 'output' || (to !== 'pending' && to !== 'skipped' && to !== 'running' && to !== 'waiting');
  const color = from === 'failed' ? 'var(--danger)' : 'var(--success)';
  return (
    <span
      aria-hidden
      className={`absolute left-[9px] top-[22px] -bottom-[6px] w-[2px] rounded-full ${flowing ? 'run-connector-flow' : ''}`}
      style={
        flowing
          ? undefined
          : reached && (from === 'success' || from === 'failed')
            ? { background: color }
            : { backgroundImage: 'linear-gradient(var(--border-strong) 50%, transparent 50%)', backgroundSize: '2px 6px' }
      }
    />
  );
}

function ExecutionView() {
  const execution = useEditorStore((s) => s.execution);
  const inspected = useEditorStore((s) => s.inspectedNodeId);
  const inspect = useEditorStore((s) => s.inspectNode);
  const cancel = useEditorStore((s) => s.cancel);
  const listRef = useRef<HTMLUListElement>(null);
  const active = !!execution && (execution.status === 'running' || execution.status === 'pending' || execution.status === 'paused');
  // The node the run is currently on (running, or paused on a Human Approval / long Wait).
  const current = execution?.nodes.find((n) => n.status === 'running') ?? execution?.nodes.find((n) => n.status === 'waiting');
  const currentId = current?.node_id;

  // Keep the step the run is on in view as the run moves forward.
  useEffect(() => {
    if (!currentId || !listRef.current) return;
    const el = listRef.current.querySelector<HTMLElement>(`[data-step="${currentId.replace(/["\\]/g, '\\$&')}"]`);
    if (el) scrollWithin(listRef.current, el);
  }, [currentId]);
  // When the run finishes, show its end (the output or the failed step).
  const finished = execution && !active ? execution.id : null;
  useEffect(() => {
    if (!finished || !listRef.current) return;
    const el = listRef.current.querySelector<HTMLElement>('[aria-current="true"]');
    if (el) scrollWithin(listRef.current, el);
  }, [finished]);

  if (!execution) return <p className="p-4 text-xs text-[var(--text-muted)]">No execution selected. Click Run to start one, or pick a past run in History.</p>;
  const st = EXECUTION_STATUS_STYLE[execution.status];
  const hasOutput = execution.status === 'completed';
  const progress = runProgress(execution.nodes);
  const failed = execution.nodes.find((n) => n.status === 'failed');
  const lastFinished = [...execution.nodes].reverse().find((n) => n.status === 'success' || n.status === 'failed');
  // Selection: what the user picked; otherwise follow the run while it is active, then show its result
  // (the failed node, else the workflow output, else the last node that ran).
  const following = active && !inspected;
  const showOutput = inspected === WORKFLOW_OUTPUT ? hasOutput : !inspected && !failed && hasOutput;
  const selected = showOutput
    ? undefined
    : execution.nodes.find((n) => n.node_id === inspected) ||
      failed ||
      (active ? current ?? lastFinished : lastFinished) ||
      execution.nodes[0];
  const pct = (n: number) => (progress.total ? `${(n / progress.total) * 100}%` : '0%');
  return (
    <div className="flex h-full gap-3 p-3">
      <div className="flex w-[290px] flex-shrink-0 flex-col">
        <div className="mb-2 flex items-center gap-2 text-xs">
          <span className={`h-2 w-2 flex-shrink-0 rounded-full ${active ? 'animate-pulse' : ''}`} style={{ background: st.color }} />
          <span className="font-semibold" style={{ color: st.color }} data-testid="execution-status">
            {st.label}
          </span>
          <span className="truncate text-[var(--text-muted)]">
            {formatDuration(execution.duration_ms)} · {execution.trigger_type}
          </span>
          {active && (
            <button className="btn-danger ml-auto px-2 py-0.5" onClick={cancel}>
              Cancel
            </button>
          )}
        </div>
        {/* Segmented progress: green = succeeded, red = failed, grey = skipped, blue (moving) = running now. */}
        <div className="mb-1 flex h-1.5 w-full overflow-hidden rounded-full" style={{ background: 'var(--surface-hover)' }} data-testid="run-progress" aria-label={`${progress.done} of ${progress.total} steps finished`}>
          <span className="h-full transition-[width] duration-500" style={{ width: pct(progress.success), background: 'var(--success)' }} />
          <span className="h-full transition-[width] duration-500" style={{ width: pct(progress.failed), background: 'var(--danger)' }} />
          <span className="h-full transition-[width] duration-500" style={{ width: pct(progress.skipped), background: 'var(--st-skipped)' }} />
          {progress.running > 0 && <span className="run-progress-active h-full" style={{ width: pct(progress.running) }} />}
        </div>
        <div className="mb-2 flex items-center justify-between text-[10.5px] text-[var(--text-muted)]">
          <span className="tabular-nums">
            {progress.done} of {progress.total} steps
            {progress.skipped ? ` · ${progress.skipped} skipped` : ''}
          </span>
          {active &&
            (following ? (
              <span className="flex items-center gap-1 text-[var(--st-running)]">
                <Radio size={10} /> following the run
              </span>
            ) : (
              <button className="font-medium text-[var(--accent)] hover:underline" onClick={() => inspect(null)} data-testid="follow-run">
                Follow the run
              </button>
            ))}
        </div>
        {execution.error && (
          <p className="mb-2 rounded-md px-2 py-1 text-[11px]" style={{ background: 'var(--error-light)', color: 'var(--danger)' }}>
            {execution.error.message}
          </p>
        )}
        <ul ref={listRef} className="relative -mr-1 flex-1 overflow-y-auto scroll-smooth pr-1" aria-label="Run results">
          {execution.nodes.map((n, i) => {
            const next = execution.nodes[i + 1];
            const isSelected = selected?.node_id === n.node_id;
            const isLast = i === execution.nodes.length - 1;
            return (
              <li key={n.node_id} className="relative pb-1.5" data-step={n.node_id} data-status={n.status}>
                {(!isLast || hasOutput) && <StepConnector from={n.status} to={next ? next.status : 'output'} />}
                <button
                  onClick={() => inspect(n.node_id)}
                  aria-current={isSelected ? 'true' : undefined}
                  className={`flex w-full items-center gap-2.5 rounded-lg py-1 pl-0 pr-2 text-left text-[11px] transition-colors hover:bg-[var(--surface-hover)] ${isSelected ? 'bg-[var(--surface-hover)]' : ''} ${n.status === 'skipped' ? 'opacity-60' : ''}`}
                >
                  <StepMarker status={n.status} />
                  <span className="min-w-0 flex-1">
                    <span className={`block truncate ${n.status === 'running' ? 'font-semibold' : 'font-medium'} text-[var(--text-primary)]`}>{n.label}</span>
                    <span className="block truncate font-mono text-[9.5px] text-[var(--text-muted)]">{n.operation}</span>
                  </span>
                  <span className="flex-shrink-0 text-right tabular-nums" style={{ color: n.status === 'pending' ? 'var(--text-muted)' : NODE_STATUS_STYLE[n.status].color }}>
                    {n.status === 'skipped' || n.status === 'pending' || n.status === 'running' || n.status === 'waiting'
                      ? NODE_STATUS_STYLE[n.status].label.toLowerCase()
                      : formatDuration(n.duration_ms)}
                    {n.attempts > 1 && <span className="block text-[9px] text-[var(--text-muted)]">{n.attempts} attempts</span>}
                  </span>
                </button>
              </li>
            );
          })}
          {hasOutput && (
            <li className="relative">
              <button
                onClick={() => inspect(WORKFLOW_OUTPUT)}
                aria-current={showOutput ? 'true' : undefined}
                className={`flex w-full items-center gap-2.5 rounded-lg py-1 pr-2 text-left text-[11px] font-semibold transition-colors hover:bg-[var(--surface-hover)] ${showOutput ? 'bg-[var(--surface-hover)]' : ''}`}
                data-testid="workflow-output-entry"
              >
                <span className="relative z-[1] flex h-5 w-5 flex-shrink-0 items-center justify-center rounded-full" style={{ background: 'var(--success)' }}>
                  <FileOutput size={11} className="text-white" />
                </span>
                <span className="flex-1 truncate text-[var(--text-primary)]">Workflow output</span>
              </button>
            </li>
          )}
        </ul>
      </div>
      <div className="min-w-0 flex-1 space-y-2 overflow-y-auto">
        {execution.approval && (execution.status === 'paused' || execution.approval.status !== 'pending') && (
          <ApprovalCard key={execution.approval.id} approval={execution.approval} />
        )}
        {execution.wait && execution.status === 'paused' && execution.wait.status === 'pending' && (
          <WaitBanner wait={execution.wait} label={execution.nodes.find((n) => n.node_id === execution.wait?.node_id)?.label} />
        )}
        {showOutput ? (
          <div className="flex h-full flex-col" data-testid="workflow-output">
            <p className="mb-2 flex items-center gap-2 text-xs font-semibold text-[var(--text-primary)]">
              <FileOutput size={13} className="text-[var(--success)]" /> Workflow output
              <span className="font-normal text-[var(--text-muted)]">what the run returned</span>
            </p>
            <div className="min-h-0 flex-1 overflow-auto rounded-lg" style={{ background: 'var(--surface-sunken)' }}>
              {execution.output === null || execution.output === undefined ? (
                <p className="p-3 text-[11px] text-[var(--text-muted)]">The run returned no output.</p>
              ) : typeof execution.output === 'object' ? (
                <DataViewer value={execution.output} expandDepth={2} />
              ) : (
                <pre className="whitespace-pre-wrap break-words p-3 font-mono text-[11px] text-[var(--text-secondary)]">{String(execution.output)}</pre>
              )}
            </div>
          </div>
        ) : selected ? (
          <NodeDetail key={`${execution.id}-${selected.node_id}`} node={selected} execution={execution} />
        ) : null}
      </div>
    </div>
  );
}

function HistoryView() {
  const executions = useEditorStore((s) => s.executions);
  const open = useEditorStore((s) => s.openExecution);
  const current = useEditorStore((s) => s.execution?.id);
  if (!executions.length) return <p className="p-4 text-xs text-[var(--text-muted)]">No executions yet.</p>;
  return (
    <ul className="space-y-0.5 overflow-y-auto p-3">
      {executions.map((e) => {
        const st = EXECUTION_STATUS_STYLE[e.status];
        return (
          <li key={e.id}>
            <button onClick={() => open(e.id)} className={`flex w-full items-center gap-3 rounded-md px-2 py-1.5 text-left text-[11px] hover:bg-[var(--surface-hover)] ${current === e.id ? 'bg-[var(--surface-hover)]' : ''}`}>
              <StatusDot color={st.color} />
              <span className="w-20" style={{ color: st.color }}>
                {st.label}
              </span>
              <span className="w-36 text-[var(--text-secondary)]">{e.created_at ? new Date(e.created_at).toLocaleString() : ''}</span>
              <span className="w-16 text-[var(--text-muted)]">{e.trigger_type}</span>
              <span className="w-16 text-[var(--text-muted)]">{formatDuration(e.duration_ms)}</span>
              <span className="flex-1 truncate text-[var(--danger)]">{e.error?.message || ''}</span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}

/** Validation issues grouped by node in the workflow's order (workflow-level issues first). */
export function groupIssues(issues: ValidationIssue[], order: string[]): { nodeId: string | null; issues: ValidationIssue[] }[] {
  const groups = new Map<string | null, ValidationIssue[]>();
  issues.forEach((i) => {
    const key = i.node_id ?? null;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(i);
  });
  const rank = (id: string | null) => (id === null ? -1 : order.indexOf(id) === -1 ? order.length : order.indexOf(id));
  return Array.from(groups.entries())
    .sort(([a], [b]) => rank(a) - rank(b))
    .map(([nodeId, list]) => ({ nodeId, issues: list }));
}

function ProblemsView() {
  const validation = useEditorStore((s) => s.validation);
  const select = useEditorStore((s) => s.selectNode);
  const nodes = useEditorStore((s) => s.nodes);
  if (!validation) return <p className="p-4 text-xs text-[var(--text-muted)]">Click Validate (or Run) to check the workflow.</p>;
  if (!validation.issues.length)
    return validation.unshown_errors ? (
      <p className="p-4 text-xs text-[var(--text-muted)]">The problems shown earlier are fixed. Click Validate to check your latest changes.</p>
    ) : (
      <p className="flex items-center gap-2 p-4 text-xs text-[var(--success)]">
        <Check size={14} /> No problems. The workflow is ready to run.
      </p>
    );
  const labels = new Map(nodes.map((n) => [n.id, n.data.node.label]));
  const errors = validation.issues.filter((i) => i.severity === 'error').length;
  const warnings = validation.issues.length - errors;
  return (
    <div className="h-full overflow-y-auto p-3" data-testid="problems">
      <p className="mb-2 text-[11px] text-[var(--text-muted)]">
        {errors > 0 ? <b className="text-[var(--danger)]">{errors} to fix before running</b> : <b className="text-[var(--success)]">Ready to run</b>}
        {warnings > 0 && <span> · {warnings} warning{warnings === 1 ? '' : 's'} (do not block the run)</span>}
        <span> · click a problem to open the node</span>
      </p>
      <div className="space-y-2">
        {groupIssues(validation.issues, nodes.map((n) => n.id)).map(({ nodeId, issues }) => (
          <section key={nodeId ?? '__workflow__'} className="rounded-lg border border-[var(--border)]">
            <p className="border-b border-[var(--border)] px-2.5 py-1.5 text-[11px] font-semibold text-[var(--text-primary)]">
              {nodeId ? labels.get(nodeId) ?? nodeId : 'Workflow'}
              {nodeId && <code className="ml-1.5 font-normal text-[var(--text-muted)]">{nodeId}</code>}
            </p>
            <ul>
              {issues.map((i, idx) => {
                const error = i.severity === 'error';
                const Icon = error ? CircleAlert : AlertTriangle;
                return (
                  <li key={idx}>
                    <button
                      onClick={() => i.node_id && select(i.node_id)}
                      className="flex w-full gap-2 px-2.5 py-1.5 text-left text-[11px] hover:bg-[var(--surface-hover)]"
                      data-code={i.code}
                    >
                      <Icon size={12} className="mt-px flex-shrink-0" style={{ color: error ? 'var(--danger)' : 'var(--warning)' }} />
                      <span className="min-w-0 flex-1">
                        {i.field_label && <b className="text-[var(--text-secondary)]">{i.field_label}: </b>}
                        <span className="text-[var(--text-primary)]">{i.message}</span>
                        {i.suggestion && <span className="block text-[var(--text-muted)]">{i.suggestion}</span>}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          </section>
        ))}
      </div>
    </div>
  );
}

const HEIGHT_KEY = 'agentworks.executionPanelHeight';
const MIN_HEIGHT = 160;

function maxHeight(): number {
  return typeof window === 'undefined' ? 600 : Math.max(MIN_HEIGHT, Math.round(window.innerHeight * 0.7));
}

function clampHeight(h: number): number {
  return Math.min(maxHeight(), Math.max(MIN_HEIGHT, Math.round(h)));
}

function saveHeight(h: number) {
  try {
    window.localStorage.setItem(HEIGHT_KEY, String(h));
  } catch {
    /* storage unavailable: the height simply is not remembered */
  }
}

/** Panel height in px: drag the top edge or use the arrow keys; remembered per browser (best effort). */
export function usePanelHeight(): [number, (e: React.PointerEvent) => void, (delta: number) => void] {
  const [height, setHeight] = useState(300);
  const dragging = useRef<{ startY: number; startH: number } | null>(null);
  useEffect(() => {
    try {
      const saved = Number(window.localStorage.getItem(HEIGHT_KEY));
      if (saved) setHeight(clampHeight(saved));
    } catch {
      /* keep the default */
    }
  }, []);
  const onMove = useCallback((e: PointerEvent) => {
    if (dragging.current) setHeight(clampHeight(dragging.current.startH + (dragging.current.startY - e.clientY)));
  }, []);
  const onUp = useCallback(() => {
    dragging.current = null;
    document.body.style.cursor = '';
    window.removeEventListener('pointermove', onMove);
    window.removeEventListener('pointerup', onUp);
    setHeight((h) => {
      saveHeight(h);
      return h;
    });
  }, [onMove]);
  const start = (e: React.PointerEvent) => {
    e.preventDefault();
    dragging.current = { startY: e.clientY, startH: height };
    document.body.style.cursor = 'row-resize';
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  };
  const nudge = (delta: number) =>
    setHeight((h) => {
      const next = clampHeight(h + delta);
      saveHeight(next);
      return next;
    });
  return [height, start, nudge];
}

export default function ExecutionPanel() {
  const open = useEditorStore((s) => s.bottomOpen);
  const tab = useEditorStore((s) => s.bottomTab);
  const setBottom = useEditorStore((s) => s.setBottom);
  const problemCount = useEditorStore((s) => s.validation?.issues.filter((i) => i.severity === 'error').length ?? 0);
  const tabs: [BottomTab, string][] = [
    ['execution', 'Execution'],
    ['history', 'History'],
    ['problems', `Problems${problemCount ? ` (${problemCount})` : ''}`],
  ];
  const TAB_ICON = { execution: Activity, history: HistoryIcon, problems: CircleAlert } as const;
  const [height, startResize, nudge] = usePanelHeight();
  return (
    <section className="hud relative flex flex-shrink-0 flex-col overflow-hidden rounded-2xl" style={{ height: open ? height : 40 }} aria-label="Execution panel">
      {open && (
        <div
          role="separator"
          aria-orientation="horizontal"
          aria-label="Resize execution panel (drag, or use the arrow keys)"
          aria-valuenow={height}
          tabIndex={0}
          onPointerDown={startResize}
          onKeyDown={(e) => {
            if (e.key === 'ArrowUp') nudge(24);
            if (e.key === 'ArrowDown') nudge(-24);
          }}
          className="group absolute inset-x-0 top-0 z-10 flex h-2 cursor-row-resize items-center justify-center focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400/60"
          data-testid="panel-resize"
        >
          <GripHorizontal size={12} className="text-[var(--text-muted)] opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100" />
        </div>
      )}
      <div className={`flex h-10 flex-shrink-0 items-center gap-1 px-2 ${open ? 'border-b border-[var(--border)]' : ''}`}>
        {tabs.map(([t, label]) => {
          const Icon = TAB_ICON[t as keyof typeof TAB_ICON] ?? Activity;
          const active = open && tab === t;
          return (
            <button
              key={t}
              onClick={() => setBottom(true, t)}
              className={`flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-[11px] font-medium transition-all ${
                active ? 'bg-tint/[0.07] text-[var(--text-primary)] shadow-[inset_0_0_0_1px_var(--border)]' : 'text-[var(--text-muted)] hover:text-[var(--text-secondary)]'
              } ${t === 'problems' && problemCount ? '!text-rose-300' : ''}`}
            >
              <Icon size={12} />
              {label}
            </button>
          );
        })}
        <button
          className="ml-auto flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] text-[var(--text-muted)] transition-colors hover:bg-tint/[0.05] hover:text-[var(--text-primary)]"
          onClick={() => setBottom(!open)}
          aria-expanded={open}
          aria-label={open ? 'Collapse execution panel' : 'Expand execution panel'}
        >
          {open ? 'Collapse' : 'Expand'}
          {open ? <ChevronDown size={13} /> : <ChevronUp size={13} />}
        </button>
      </div>
      {open && (
        <div className="min-h-0 flex-1 overflow-hidden">
          {tab === 'execution' && <ExecutionView />}
          {tab === 'history' && <HistoryView />}
          {tab === 'problems' && <ProblemsView />}
        </div>
      )}
    </section>
  );
}

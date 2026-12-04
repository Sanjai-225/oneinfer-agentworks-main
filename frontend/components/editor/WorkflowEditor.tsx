'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Background, BackgroundVariant, Controls, MiniMap, ReactFlow, type Edge, type ReactFlowInstance } from '@xyflow/react';
import { AlertTriangle, ArrowLeft, CheckCircle2, CircleAlert, Info, KeyRound, Loader2, PanelLeftOpen, Play, Save, Sparkles, Square, X } from 'lucide-react';
import '@xyflow/react/dist/style.css';

import AppLink from '@/components/AppLink';
import ChatPanel from '@/components/ChatPanel';
import WorkflowNodeComponent from '@/components/CustomNode';
import { CredentialsDialog, RunDialog } from '@/components/editor/Dialogs';
import ExecutionPanel from '@/components/editor/ExecutionPanel';
import NodeConfigPanel from '@/components/editor/NodeConfigPanel';
import NodeDetailsView from '@/components/editor/NodeDetailsView';
import NodeLibrary from '@/components/editor/NodeLibrary';
import { api } from '@/lib/api';
import { EXTERNAL_TRIGGERS, TRIGGER_LABEL, newExternalRuns, runPayloadHint, runPayloadTemplate } from '@/lib/runHelpers';
import { categoryColor } from '@/lib/status';
import type { FlowNode } from '@/lib/workflowMapping';
import { useEditorStore } from '@/store/editorStore';
import type { ExecutionSummary, WorkflowDefinition } from '@/types/workflow';

const nodeTypes = { workflow: WorkflowNodeComponent };

/**
 * When the AI Designer updates the workflow on the canvas, nodes it kept stay where the user put them. Only when
 * every node of the result already has a place is the layout kept; otherwise the whole graph is laid out again
 * (new nodes would otherwise land on top of existing ones).
 */
export function keepPositions(def: WorkflowDefinition, current: Pick<FlowNode, 'id' | 'position'>[]): WorkflowDefinition {
  const placed = new Map(current.map((n) => [n.id, n.position]));
  if (!def.nodes.length || !def.nodes.every((n) => placed.has(n.id))) return def;
  return { ...def, nodes: def.nodes.map((n) => ({ ...n, ui: { ...(n.ui || {}), position: placed.get(n.id)! } })) };
}

/** Wait this long after the last edit before re-validating in the background. */
export const LIVE_VALIDATION_DELAY_MS = 700;

/** True when a key press belongs to a text field, select or editor (arrow keys must keep working there). */
export function isTypingTarget(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el) return false;
  if (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName)) return true;
  return !!el.closest?.('[role="textbox"], .cm-editor, [contenteditable="true"]');
}

/**
 * After Validate / Run has shown problems, re-check in the background whenever something that affects validation
 * changes (nodes, their configuration, connections; not positions or selection), so a fixed problem disappears
 * from the field, the canvas and the Problems list. New problems are never added here: they appear on the next
 * Validate / Run (liveValidate does nothing while no problems are shown).
 */
function useLiveValidation(enabled: boolean) {
  const nodes = useEditorStore((s) => s.nodes);
  const edges = useEditorStore((s) => s.edges);
  const key = useMemo(
    () =>
      JSON.stringify([
        nodes.map((n) => [n.id, n.data.node.operation, n.data.node.label, n.data.node.config, n.data.node.inputs]),
        edges.map((e) => [e.id, e.source, e.target, e.sourceHandle, e.targetHandle]),
      ]),
    [nodes, edges],
  );
  const hasNodes = nodes.length > 0;
  const shown = useEditorStore((s) => s.validation !== null);
  useEffect(() => {
    if (!enabled || !hasNodes || !shown) return;
    const t = setTimeout(() => void useEditorStore.getState().liveValidate(), LIVE_VALIDATION_DELAY_MS);
    return () => clearTimeout(t);
  }, [key, enabled, hasNodes, shown]);
}

/** Toolbar chip, shown after Validate / Run: the problems still open (click to see them). */
function ValidationChip() {
  const validation = useEditorStore((s) => s.validation);
  const checking = useEditorStore((s) => s.liveValidating || s.busy === 'validating');
  const setBottom = useEditorStore((s) => s.setBottom);
  const nodes = useEditorStore((s) => s.nodes.length);
  if (!nodes || !validation) return null;
  const errors = validation.issues.filter((i) => i.severity === 'error').length;
  const warnings = validation.issues.filter((i) => i.severity === 'warning').length;
  const recheck = !errors && (validation.unshown_errors ?? 0) > 0; // shown ones fixed, but edits since need a check
  const color = errors ? 'var(--danger)' : recheck ? 'var(--text-muted)' : warnings ? 'var(--warning)' : 'var(--success)';
  const Icon = checking ? Loader2 : errors ? CircleAlert : recheck ? CircleAlert : warnings ? AlertTriangle : CheckCircle2;
  const text = errors
    ? `${errors} problem${errors === 1 ? '' : 's'}`
    : recheck
      ? 'Validate again'
      : warnings
        ? `${warnings} warning${warnings === 1 ? '' : 's'}`
        : 'Ready to run';
  return (
    <button
      type="button"
      onClick={() => setBottom(true, 'problems')}
      className="flex flex-shrink-0 items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-medium transition-colors hover:bg-tint/[0.04]"
      style={{ color, borderColor: 'color-mix(in srgb, currentColor 30%, transparent)' }}
      title="Checked automatically while you edit. Click to see the problems."
      data-testid="validation-chip"
    >
      <Icon size={12} className={checking ? 'animate-spin' : ''} />
      {text}
    </button>
  );
}

function Notice() {
  const notice = useEditorStore((s) => s.notice);
  const setNotice = useEditorStore((s) => s.setNotice);
  useEffect(() => {
    if (!notice || notice.kind === 'error') return;
    const t = setTimeout(() => setNotice(null), 4000);
    return () => clearTimeout(t);
  }, [notice, setNotice]);
  if (!notice) return null;
  const color = notice.kind === 'error' ? 'var(--danger)' : notice.kind === 'success' ? 'var(--success)' : 'var(--accent)';
  const Icon = notice.kind === 'error' ? CircleAlert : notice.kind === 'success' ? CheckCircle2 : Info;
  return (
    <div
      className="hud animate-fade-up absolute left-1/2 top-[76px] z-40 flex w-[min(36rem,calc(100%-1.5rem))] -translate-x-1/2 items-start gap-2 rounded-xl px-3 py-2.5 text-xs"
      style={{ color }}
      role="status"
    >
      <Icon size={15} className="mt-px flex-shrink-0" />
      <span className="flex-1">{notice.text}</span>
      <button onClick={() => setNotice(null)} className="text-[var(--text-muted)] transition-colors hover:text-[var(--text-primary)]" aria-label="Dismiss">
        <X size={14} />
      </button>
    </div>
  );
}

export default function WorkflowEditor({ workflowId }: { workflowId: string | null }) {
  const s = useEditorStore();
  // The left dock shows ONE panel at a time: the node library (default) or the AI Designer, which replaces it
  // only while it is opened from the toolbar.
  const [showDesigner, setShowDesigner] = useState(false);
  const [showRun, setShowRun] = useState(false);
  const [showCreds, setShowCreds] = useState(false);
  const [dockOpen, setDockOpen] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const flow = useRef<ReactFlowInstance<FlowNode, Edge> | null>(null);

  useEffect(() => {
    const st = useEditorStore.getState();
    st.reset();
    setShowDesigner(false);
    st.loadRegistry().catch((e) => setLoadError(`Could not load the node registry: ${e.message}`));
    if (workflowId) {
      st.loadWorkflow(workflowId).catch((e) => setLoadError(`Could not load workflow: ${e.message}`));
    }
    return () => useEditorStore.getState().pollController?.abort();
  }, [workflowId]);

  useLiveValidation(s.registry.length > 0);

  // Keyboard: ← / → step through the nodes (in run order) while a node's configuration is open. Captured before
  // React Flow so the arrows do not also nudge the selected node on the canvas; ignored while typing.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || showRun || showCreds || isTypingTarget(e.target)) return;
      const st = useEditorStore.getState();
      if (!st.selectedNodeId && !st.detailsNodeId) return;
      if (st.navigateNode(e.key === 'ArrowRight' ? 1 : -1)) {
        e.preventDefault();
        e.stopPropagation();
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [showRun, showCreds]);

  // Bring the node opened with the keyboard into view (keeps the zoom level).
  const focusRequest = s.focusRequest;
  useEffect(() => {
    if (!focusRequest || !flow.current) return;
    const target = flow.current.getNode(focusRequest.id);
    if (!target) return;
    const zoom = flow.current.getZoom();
    const w = target.measured?.width ?? 244;
    const h = target.measured?.height ?? 120;
    void flow.current.setCenter(target.position.x + w / 2, target.position.y + h / 2, { zoom, duration: 300 });
  }, [focusRequest]);

  // While a run is active, the connections into the running node animate (data flowing into it).
  const execution = s.execution;
  const runActive = !!execution && (execution.status === 'running' || execution.status === 'pending');
  const flowEdges = useMemo(() => {
    if (!runActive || !execution) return s.edges;
    const status = new Map(execution.nodes.map((n) => [n.node_id, n.status]));
    return s.edges.map((e) =>
      status.get(e.target) === 'running' && status.get(e.source) === 'success' ? { ...e, animated: true } : e,
    );
  }, [s.edges, execution, runActive]);

  // Seed a Click Trigger (core.manual_trigger) in new, empty workflows once the registry is available.
  useEffect(() => {
    const st = useEditorStore.getState();
    if (!workflowId && st.nodes.length === 0 && st.registryByOp['core.manual_trigger']) {
      st.addNode(st.registryByOp['core.manual_trigger'], { x: 0, y: 0 });
      useEditorStore.setState({ dirty: false, selectedNodeId: null });
    }
  }, [workflowId, s.registry.length]);

  // The AI Designer reports readiness in its own reply; the canvas shows problems only after Validate / Run.
  const onGenerated = useCallback((wf: WorkflowDefinition) => {
    const st = useEditorStore.getState();
    st.loadDefinition(keepPositions(wf, st.nodes), { workflowId: st.workflowId, dirty: true });
  }, []);
  // What the designer sees of the canvas (so "also notify the manager" updates it), and Undo.
  const currentDefinition = useCallback(() => {
    const st = useEditorStore.getState();
    return st.nodes.length ? st.toDefinition() : null;
  }, []);
  const restoreDefinition = useCallback((def: WorkflowDefinition | null) => {
    const st = useEditorStore.getState();
    if (def) st.loadDefinition(def, { workflowId: st.workflowId, dirty: true });
    else useEditorStore.setState({ nodes: [], edges: [], selectedNodeId: null, detailsNodeId: null, dirty: true });
  }, []);

  const trigger = s.nodes.find((n) => s.registryByOp[n.data.node.operation || '']?.is_trigger);
  const triggerOp = trigger?.data.node.operation ?? null;
  const sample = runPayloadTemplate(triggerOp, trigger?.data.node.config);

  // Runs started outside the editor (public form, webhook) appear automatically:
  // poll the history while the page is visible and open the newest new run.
  const watchedId = s.workflowId;
  const watchExternal = !!watchedId && !!triggerOp && EXTERNAL_TRIGGERS.has(triggerOp);
  useEffect(() => {
    if (!watchExternal || !watchedId) return;
    let known: Set<string> | null = null;
    let stopped = false;
    const tick = async () => {
      if (stopped || document.visibilityState !== 'visible') return;
      let rows: ExecutionSummary[];
      try {
        rows = await api.listExecutions(watchedId);
      } catch {
        return; // backend asleep / offline: try again next tick
      }
      if (stopped) return;
      if (known === null) {
        known = new Set(rows.map((r) => r.id));
        return;
      }
      const fresh = newExternalRuns(known, rows);
      rows.forEach((r) => known!.add(r.id));
      if (!fresh.length) return;
      const st = useEditorStore.getState();
      useEditorStore.setState({ executions: rows });
      const busy = st.execution && (st.execution.status === 'running' || st.execution.status === 'pending');
      if (!busy) {
        st.setNotice({ kind: 'info', text: `${TRIGGER_LABEL[fresh[0].trigger_type] ?? 'New run started'} — showing its execution.` });
        st.openExecution(fresh[0].id);
      }
    };
    tick();
    const timer = setInterval(tick, 5000);
    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, [watchExternal, watchedId]);
  const running = s.execution && (s.execution.status === 'running' || s.execution.status === 'pending');

  // Esc closes the node configuration panel (dialogs and the expanded node view handle Esc themselves).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || showRun || showCreds) return;
      const st = useEditorStore.getState();
      if (st.detailsNodeId || !st.selectedNodeId) return;
      if (isTypingTarget(e.target)) return;
      st.selectNode(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [showRun, showCreds]);

  // On narrow screens the side panels are overlays: opening the node panel folds the left dock so they never
  // cover each other.
  useEffect(() => {
    if (s.selectedNodeId && typeof window !== 'undefined' && window.innerWidth < 768) setDockOpen(false);
  }, [s.selectedNodeId]);

  return (
    <div className="flex h-full w-full flex-col gap-2 overflow-hidden bg-[var(--background)] p-2 sm:gap-3 sm:p-3">
        <header className="hud relative z-30 flex flex-shrink-0 items-center gap-2 rounded-xl px-2 py-2 sm:px-3" aria-label="Workflow toolbar">
          <AppLink to="/workflows" className="btn-icon flex-shrink-0" title="All workflows" aria-label="All workflows">
            <ArrowLeft size={16} />
          </AppLink>
          <div className="h-5 w-px flex-shrink-0 bg-tint/[0.08]" />
          <div className="flex min-w-0 flex-1 items-center gap-2">
            <input
              aria-label="Workflow name"
              className="min-w-0 max-w-[18rem] flex-1 truncate rounded-md border border-transparent bg-transparent px-1.5 py-1 text-sm font-semibold tracking-tight text-[var(--text-primary)] outline-none transition-colors hover:border-tint/[0.08] hover:bg-tint/[0.03] focus:border-indigo-400/40 focus:bg-tint/[0.04]"
              value={s.name}
              onChange={(e) => s.setMeta({ name: e.target.value })}
            />
            <span className="hidden flex-shrink-0 items-center gap-2 text-[11px] text-[var(--text-muted)] lg:flex" data-testid="save-state">
              {!s.workflowId ? (
                <span className="mono-badge">not saved</span>
              ) : s.dirty ? (
                <span className="flex items-center gap-1 text-amber-300/90">
                  <span className="h-1.5 w-1.5 rounded-full bg-amber-400" />
                  unsaved changes
                </span>
              ) : (
                <span className="flex items-center gap-1">
                  <CheckCircle2 size={11} className="text-[var(--success)]" />
                  saved
                </span>
              )}
              <ValidationChip />
            </span>
          </div>
          <div className="flex flex-shrink-0 items-center gap-1.5 sm:gap-2">
            {s.workflowId && (
              <label
                className="flex cursor-pointer select-none items-center gap-2 rounded-lg px-1.5 py-1 text-[11px] font-medium text-[var(--text-secondary)]"
                title="Webhook and form triggers only start runs while the workflow is active. Click and chat runs always work."
              >
                <input type="checkbox" aria-label="Workflow active" className="peer sr-only" checked={s.active} onChange={(e) => s.setActive(e.target.checked)} />
                <span
                  className="relative h-[18px] w-8 flex-shrink-0 rounded-full border transition-all duration-200 peer-focus-visible:ring-2 peer-focus-visible:ring-indigo-400/50"
                  style={
                    s.active
                      ? { background: 'linear-gradient(135deg,#10b981,#06b6d4)', borderColor: 'rgba(110,231,183,0.5)', boxShadow: '0 0 14px rgba(16,185,129,0.45)' }
                      : { background: 'var(--toggle-off-bg)', borderColor: 'var(--toggle-off-border)' }
                  }
                >
                  <span className={`absolute top-1/2 h-3 w-3 -translate-y-1/2 rounded-full bg-white shadow transition-all duration-200 ${s.active ? 'left-[15px]' : 'left-[2px] opacity-70'}`} />
                </span>
                <span className={`hidden sm:inline ${s.active ? 'text-emerald-300' : ''}`}>{s.active ? 'Active' : 'Inactive'}</span>
              </label>
            )}
            <div className="flex items-center rounded-lg border border-tint/[0.08] bg-tint/[0.03] p-0.5">
              <button
                className={`flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium transition-all active:scale-[0.97] ${showDesigner && dockOpen ? 'bg-[var(--accent-light)] text-violet-200 shadow-[inset_0_0_0_1px_rgb(var(--tw-violet-400)/0.35)]' : 'text-violet-300 hover:bg-violet-500/10'}`}
                onClick={() => {
                  // Opens the AI Designer in place of the node library; clicking again returns to the nodes.
                  setDockOpen(true);
                  setShowDesigner((v) => !(v && dockOpen));
                }}
                title={showDesigner && dockOpen ? 'Close the AI Designer (back to the nodes)' : 'Open the AI Designer'}
                aria-pressed={showDesigner && dockOpen}
                data-testid="toolbar-ai-designer"
              >
                <Sparkles size={14} />
                <span className="hidden md:inline">AI Designer</span>
              </button>
              <button
                className="flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium text-[var(--text-secondary)] transition-all hover:bg-tint/[0.06] hover:text-[var(--text-primary)] active:scale-[0.97]"
                onClick={() => setShowCreds(true)}
                title="Credentials"
              >
                <KeyRound size={14} />
                <span className="hidden md:inline">Credentials</span>
              </button>
              <button
                className="flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium text-[var(--text-secondary)] transition-all hover:bg-tint/[0.06] hover:text-[var(--text-primary)] active:scale-[0.97] disabled:pointer-events-none disabled:opacity-40"
                onClick={() => s.validate()}
                disabled={!!s.busy || !s.nodes.length}
                title="Validate"
              >
                {s.busy === 'validating' ? <Loader2 size={14} className="animate-spin" /> : <CheckCircle2 size={14} />}
                <span className="hidden md:inline">{s.busy === 'validating' ? 'Validating…' : 'Validate'}</span>
              </button>
              <button
                className="flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium text-[var(--text-secondary)] transition-all hover:bg-tint/[0.06] hover:text-[var(--text-primary)] active:scale-[0.97] disabled:pointer-events-none disabled:opacity-40"
                onClick={() => s.save()}
                disabled={!!s.busy || !s.nodes.length}
                title="Save"
              >
                {s.busy === 'saving' ? <Loader2 size={14} className="animate-spin" /> : <Save size={14} />}
                <span className="hidden md:inline">{s.busy === 'saving' ? 'Saving…' : 'Save'}</span>
              </button>
            </div>
            {running ? (
              <button className="btn-danger px-3 py-[7px]" onClick={() => s.cancel()} title="Cancel run">
                <Square size={12} fill="currentColor" />
                <span className="hidden sm:inline">Cancel run</span>
              </button>
            ) : (
              <button
                className="btn-run px-3.5 py-[7px]"
                onClick={async () => {
                  // Validate first (missing keys, config, connections); the dialog opens only for a runnable workflow.
                  if (await s.prepareRun()) setShowRun(true);
                }}
                disabled={!!s.busy || !s.nodes.length}
                data-testid="toolbar-run"
              >
                {s.busy === 'starting' ? <Loader2 size={13} className="animate-spin" /> : <Play size={13} fill="currentColor" />}
                {s.busy === 'starting' ? 'Starting…' : 'Run'}
              </button>
            )}
          </div>
        </header>

      {/* Work area: every panel has its own space (no panel covers another or the canvas on wide screens). */}
      <div className="relative flex min-h-0 flex-1 gap-2 sm:gap-3">
        {/* Left dock: ONE panel at a time — the node library by default, the AI Designer while it is open. Its own
            column beside the canvas (never on top of another panel); an overlay only on phone-sized screens. */}
        {dockOpen && (
          <aside
            key={showDesigner ? 'designer' : 'nodes'}
            className="hud animate-slide-in-left z-30 flex w-80 flex-shrink-0 flex-col overflow-hidden rounded-2xl max-md:absolute max-md:bottom-0 max-md:left-0 max-md:top-0 max-md:max-w-[calc(100%-1rem)]"
            aria-label={showDesigner ? 'AI Workflow Designer' : 'Node library'}
            data-testid="left-dock"
            data-panel={showDesigner ? 'designer' : 'nodes'}
          >
            {showDesigner ? (
              <ChatPanel
                onWorkflowGenerated={onGenerated}
                getCurrent={currentDefinition}
                onRestore={restoreDefinition}
                onClose={() => setShowDesigner(false)}
                onCollapse={() => setDockOpen(false)}
              />
            ) : (
              <NodeLibrary onCollapse={() => setDockOpen(false)} />
            )}
          </aside>
        )}

        {/* Centre column: canvas on top, execution panel below (resizable). */}
        <div className="flex min-w-0 flex-1 flex-col gap-2 sm:gap-3">
          <div className="canvas-surface relative min-h-[160px] flex-1 overflow-hidden rounded-2xl border border-tint/[0.06]">
            {/* Infinite canvas */}
            <main className="absolute inset-0" aria-label="Workflow canvas">
              <ReactFlow<FlowNode>
                nodes={s.nodes}
                edges={flowEdges}
                onInit={(instance) => (flow.current = instance)}
                nodeTypes={nodeTypes}
                onNodesChange={s.onNodesChange}
                onEdgesChange={s.onEdgesChange}
                onConnect={s.onConnect}
                onNodeClick={(_, n) => s.selectNode(n.id)}
                onNodeDoubleClick={(_, n) => s.openNodeDetails(n.id)}
                onPaneClick={() => s.selectNode(null)}
                deleteKeyCode={['Backspace', 'Delete']}
                fitView
                fitViewOptions={{ padding: 0.25 }}
                minZoom={0.2}
                maxZoom={2}
                proOptions={{ hideAttribution: true }}
                colorMode="light"
              >
                <Background variant={BackgroundVariant.Dots} gap={24} size={1.1} color="var(--canvas-dot)" />
                <Controls position="bottom-left" aria-label="Canvas zoom controls" />
                <MiniMap
                  position="bottom-right"
                  pannable
                  zoomable
                  className="!hidden md:!block"
                  maskColor="var(--minimap-mask)"
                  nodeColor={(n) => categoryColor(s.registryByOp[(n.data as any)?.node?.operation]?.category)}
                  nodeBorderRadius={6}
                />
              </ReactFlow>
              {s.nodes.length === 0 && (
                <div className="pointer-events-none absolute inset-0 flex items-center justify-center p-6 text-center">
                  <div className="flex flex-col items-center gap-3">
                    <span className="flex h-12 w-12 items-center justify-center rounded-lg bg-[var(--accent-light)] text-indigo-300">
                      <Sparkles size={20} />
                    </span>
                    <p className="max-w-xs text-xs text-[var(--text-muted)]">Add nodes from the library, or describe a workflow to the AI Designer.</p>
                  </div>
                </div>
              )}
            </main>


            {loadError && (
              <p className="hud absolute left-1/2 top-3 z-30 flex w-[min(36rem,calc(100%-1.5rem))] -translate-x-1/2 items-center gap-2 rounded-xl px-3 py-2 text-xs text-rose-300" role="alert">
                <AlertTriangle size={14} className="flex-shrink-0" />
                {loadError}
              </p>
            )}

            <Notice />

            {!dockOpen && (
              <button
                className="hud absolute left-3 top-3 z-20 flex items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-medium text-[var(--text-secondary)] transition-all hover:border-tint/[0.18] hover:text-[var(--text-primary)]"
                onClick={() => setDockOpen(true)}
                title="Open panel"
                aria-expanded={false}
              >
                <PanelLeftOpen size={15} />
                {showDesigner ? 'AI Designer' : 'Nodes'}
              </button>
            )}
          </div>

          <ExecutionPanel />
        </div>

        {/* Right: node configuration (static column on large screens, overlay on small ones). The expanded
            Input | Parameters | Output view is a full-screen dialog and replaces it while open. */}
        {s.detailsNodeId ? <NodeDetailsView /> : <NodeConfigPanel />}
      </div>


      {showRun && (
        <RunDialog
          initial={sample}
          hint={runPayloadHint(triggerOp)}
          chat={triggerOp === 'core.chat_trigger'}
          onClose={() => setShowRun(false)}
          onRun={(input) => {
            setShowRun(false);
            s.run(input);
          }}
        />
      )}
      {showCreds && <CredentialsDialog onClose={() => setShowCreds(false)} />}
    </div>
  );
}

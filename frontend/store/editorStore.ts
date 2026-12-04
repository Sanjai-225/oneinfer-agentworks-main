'use client';

/*
 * Editor state. The canonical workflow is rebuilt from React Flow state on save/validate/run
 * (flowToCanonical). Execution state is ONLY ever set from backend responses.
 */

import { addEdge, applyEdgeChanges, applyNodeChanges, type Connection, type Edge, type EdgeChange, type NodeChange } from '@xyflow/react';
import { create } from 'zustand';

import { api, ApiError, pollExecution } from '@/lib/api';
import { nav } from '@/lib/host';
import {
  canonicalToFlow,
  edgeStyleFor,
  executionOrder,
  flowToCanonical,
  neighbourNode,
  newNodeFromDefinition,
  uniqueEdgeId,
  uniqueNodeId,
  type FlowNode,
} from '@/lib/workflowMapping';
import type {
  ExecutionDetail,
  ExecutionSummary,
  LegacyNodeType,
  NodeDefinition,
  ValidationIssue,
  ValidationResult,
  WorkflowDefinition,
  WorkflowNode,
} from '@/types/workflow';

export type BottomTab = 'execution' | 'history' | 'problems';

interface EditorState {
  workflowId: string | null;
  /** Saved workflow's activation state (webhook/form triggers only fire when active). */
  active: boolean;
  name: string;
  description: string;
  dirty: boolean;
  nodes: FlowNode[];
  edges: Edge[];
  selectedNodeId: string | null;
  /** Node shown in the expanded Input | Parameters | Output view (null = closed). */
  detailsNodeId: string | null;
  registry: NodeDefinition[];
  registryByOp: Record<string, NodeDefinition>;
  /** Category order as reported by the backend registry. */
  categories: string[];
  /** Removed node types, used to label preserved legacy nodes in old workflows. */
  legacyTypes: Record<string, LegacyNodeType>;
  validation: ValidationResult | null;
  /** True while a background (live) validation request is in flight. */
  liveValidating: boolean;
  /** Ask the canvas to bring a node into view (set by keyboard navigation; `n` makes repeats distinct). */
  focusRequest: { id: string; n: number } | null;
  execution: ExecutionDetail | null;
  executions: ExecutionSummary[];
  bottomOpen: boolean;
  bottomTab: BottomTab;
  inspectedNodeId: string | null;
  busy: null | 'saving' | 'validating' | 'starting';
  notice: { kind: 'info' | 'error' | 'success'; text: string } | null;
  pollController: AbortController | null;

  loadRegistry: () => Promise<void>;
  reset: () => void;
  loadDefinition: (def: WorkflowDefinition, opts?: { workflowId?: string | null; dirty?: boolean }) => void;
  loadWorkflow: (id: string) => Promise<void>;
  setMeta: (patch: Partial<Pick<EditorState, 'name' | 'description'>>) => void;
  onNodesChange: (changes: NodeChange<FlowNode>[]) => void;
  onEdgesChange: (changes: EdgeChange[]) => void;
  onConnect: (conn: Connection) => void;
  addNode: (def: NodeDefinition, position?: { x: number; y: number }) => void;
  updateNode: (id: string, patch: Partial<WorkflowNode>) => void;
  duplicateNode: (id: string) => void;
  deleteNode: (id: string) => void;
  selectNode: (id: string | null) => void;
  openNodeDetails: (id: string | null) => void;
  /** Open the previous (-1) or next (+1) node in run order in the open configuration panel / details view. */
  navigateNode: (step: 1 | -1) => string | null;
  toDefinition: () => WorkflowDefinition;
  save: () => Promise<string | null>;
  validate: () => Promise<ValidationResult | null>;
  /** Re-validate silently in the background (no notice, no panel change); stale responses are dropped. */
  liveValidate: () => Promise<void>;
  /** Start a run. Returns true when an execution was started. Ignored while a run is starting or active. */
  run: (input: unknown) => Promise<boolean>;
  /** Save if needed and validate for the current user (credentials, keys, config). False = problems shown. */
  prepareRun: () => Promise<boolean>;
  cancel: () => Promise<void>;
  /** Approve or reject the current execution's pending Human Approval; polling resumes afterwards. */
  decideApproval: (decision: 'approve' | 'reject', comment?: string) => Promise<boolean>;
  openExecution: (id: string) => Promise<void>;
  refreshHistory: () => Promise<void>;
  setBottom: (open: boolean, tab?: BottomTab) => void;
  inspectNode: (id: string | null) => void;
  setNotice: (n: EditorState['notice']) => void;
  setActive: (active: boolean) => Promise<void>;
}

const initial = {
  workflowId: null,
  active: true,
  name: 'Untitled workflow',
  description: '',
  dirty: false,
  nodes: [] as FlowNode[],
  edges: [] as Edge[],
  selectedNodeId: null,
  detailsNodeId: null,
  validation: null,
  liveValidating: false,
  focusRequest: null,
  execution: null,
  executions: [] as ExecutionSummary[],
  bottomOpen: false,
  bottomTab: 'execution' as BottomTab,
  inspectedNodeId: null,
  busy: null,
  notice: null,
  pollController: null,
};

/** True while an execution is pending, running or waiting for a human decision. */
export function isRunActive(execution: { status: string } | null | undefined): boolean {
  return !!execution && ['pending', 'running'].includes(execution.status);
}

/** Identity of a problem across validations (its wording may change while it is being fixed). */
export function issueKey(i: Pick<ValidationIssue, 'code' | 'category' | 'node_id' | 'edge_id' | 'field'>): string {
  return [i.code || i.category, i.node_id || '', i.edge_id || '', i.field || ''].join('|');
}

/**
 * Refresh the problems shown since the last Validate / Run with a new result: problems that are gone (fixed)
 * disappear, still-present ones get their current wording, and problems that are new since then are NOT added
 * (they are counted in `unshown_errors` and appear on the next Validate / Run).
 */
export function keepShownIssues(shown: ValidationResult, fresh: ValidationResult): ValidationResult {
  const current = new Map(fresh.issues.map((i) => [issueKey(i), i]));
  const issues = shown.issues.map((i) => current.get(issueKey(i))).filter((i): i is ValidationIssue => !!i);
  const kept = new Set(issues.map(issueKey));
  const unshown = fresh.issues.filter((i) => i.severity === 'error' && !kept.has(issueKey(i))).length;
  return {
    ...fresh,
    issues,
    error_count: issues.filter((i) => i.severity === 'error').length,
    warning_count: issues.filter((i) => i.severity === 'warning').length,
    unshown_errors: unshown,
  };
}

/** Sequence number of the latest live validation request (older responses are ignored). */
let liveSeq = 0;
let focusSeq = 0;

function errorText(err: unknown): string {
  if (err instanceof ApiError) {
    const issues = err.detail?.issues || err.detail?.errors;
    if (Array.isArray(issues) && issues.length) {
      return `${err.message} ${issues.slice(0, 3).map((i: any) => i.message || `${i.field}: ${i.message}`).join(' · ')}`;
    }
    return err.message;
  }
  return err instanceof Error ? err.message : String(err);
}

export const useEditorStore = create<EditorState>((set, get) => ({
  ...initial,
  registry: [],
  registryByOp: {},
  categories: [],
  legacyTypes: {},

  loadRegistry: async () => {
    if (get().registry.length) return;
    const [catalog, legacy] = await Promise.all([
      api.registry(),
      // Labels for legacy nodes are a nicety; the editor still works (and still blocks them) without them.
      api.legacyNodeTypes().catch(() => [] as LegacyNodeType[]),
    ]);
    const byOp: Record<string, NodeDefinition> = {};
    catalog.nodes.forEach((n) => (byOp[n.operation_id] = n));
    const legacyTypes: Record<string, LegacyNodeType> = {};
    (legacy || []).forEach((l) => (legacyTypes[l.node_type] = l));
    set({ registry: catalog.nodes, registryByOp: byOp, categories: catalog.categories || [], legacyTypes });
  },

  reset: () => {
    get().pollController?.abort();
    set({ ...initial });
  },

  loadDefinition: (def, opts = {}) => {
    get().pollController?.abort();
    const { nodes, edges } = canonicalToFlow(def);
    set({
      nodes,
      edges,
      name: def.workflow_name,
      description: def.description || '',
      workflowId: opts.workflowId === undefined ? get().workflowId : opts.workflowId,
      dirty: opts.dirty ?? false,
      selectedNodeId: null,
      detailsNodeId: null,
      validation: null,
      execution: null,
      inspectedNodeId: null,
      pollController: null,
    });
  },

  loadWorkflow: async (id) => {
    const record = await api.getWorkflow(id);
    get().loadDefinition(record.definition, { workflowId: record.id, dirty: false });
    // Problems are shown only after Validate or Run, not when a workflow is opened.
    set({ validation: null, active: record.active !== false });
    await get().refreshHistory();
  },

  setMeta: (patch) => set({ ...patch, dirty: true }),

  onNodesChange: (changes) => {
    const meaningful = changes.some((c) => c.type !== 'select' && c.type !== 'dimensions');
    set({ nodes: applyNodeChanges(changes, get().nodes), ...(meaningful ? { dirty: true } : {}) });
    const removed = changes.filter((c) => c.type === 'remove').map((c) => (c as { id: string }).id);
    if (removed.includes(get().selectedNodeId || '')) set({ selectedNodeId: null });
    if (removed.includes(get().detailsNodeId || '')) set({ detailsNodeId: null });
  },

  onEdgesChange: (changes) => {
    const meaningful = changes.some((c) => c.type !== 'select');
    set({ edges: applyEdgeChanges(changes, get().edges), ...(meaningful ? { dirty: true } : {}) });
  },

  onConnect: (conn) => {
    if (!conn.source || !conn.target || conn.source === conn.target) return;
    const port = conn.sourceHandle || 'main';
    const duplicate = get().edges.some(
      (e) => e.source === conn.source && e.target === conn.target && (e.sourceHandle || 'main') === port,
    );
    if (duplicate) return;
    const edge: Edge = {
      ...conn,
      id: uniqueEdgeId(conn.source, conn.target, port),
      sourceHandle: port,
      targetHandle: conn.targetHandle || 'main',
      type: 'smoothstep',
      label: port !== 'main' ? port : undefined,
      style: edgeStyleFor(port),
    };
    set({ edges: addEdge(edge, get().edges), dirty: true });
  },

  addNode: (def, position) => {
    const existing = new Set(get().nodes.map((n) => n.id));
    const id = uniqueNodeId(def, existing);
    const last = get().nodes[get().nodes.length - 1];
    const pos = position || (last ? { x: last.position.x + 300, y: last.position.y } : { x: 0, y: 0 });
    const node: FlowNode = { id, type: 'workflow', position: pos, data: { node: newNodeFromDefinition(def, id) } };
    set({ nodes: [...get().nodes, node], selectedNodeId: id, dirty: true });
  },

  updateNode: (id, patch) => {
    set({
      nodes: get().nodes.map((n) => (n.id === id ? { ...n, data: { ...n.data, node: { ...n.data.node, ...patch } } } : n)),
      dirty: true,
    });
  },

  duplicateNode: (id) => {
    const src = get().nodes.find((n) => n.id === id);
    if (!src) return;
    const def = get().registryByOp[src.data.node.operation || ''];
    const existing = new Set(get().nodes.map((n) => n.id));
    const newId = def ? uniqueNodeId(def, existing) : `${id}_copy`;
    const copy: FlowNode = {
      ...src,
      id: newId,
      selected: false,
      position: { x: src.position.x + 40, y: src.position.y + 80 },
      data: { node: { ...JSON.parse(JSON.stringify(src.data.node)), id: newId, label: `${src.data.node.label} (copy)` } },
    };
    set({ nodes: [...get().nodes, copy], selectedNodeId: newId, dirty: true });
  },

  deleteNode: (id) => {
    set({
      nodes: get().nodes.filter((n) => n.id !== id),
      edges: get().edges.filter((e) => e.source !== id && e.target !== id),
      selectedNodeId: get().selectedNodeId === id ? null : get().selectedNodeId,
      detailsNodeId: get().detailsNodeId === id ? null : get().detailsNodeId,
      dirty: true,
    });
  },

  selectNode: (id) => set({ selectedNodeId: id }),
  openNodeDetails: (id) => set(id ? { detailsNodeId: id, selectedNodeId: id } : { detailsNodeId: null }),

  navigateNode: (step) => {
    const s = get();
    const current = s.detailsNodeId ?? s.selectedNodeId;
    const next = neighbourNode(executionOrder(s.nodes, s.edges), current, step);
    if (!next || next === current) return null;
    focusSeq += 1;
    set({
      // Keep React Flow's own selection in step so the highlighted card follows the panel.
      nodes: s.nodes.map((n) => (n.selected === (n.id === next) ? n : { ...n, selected: n.id === next })),
      selectedNodeId: next,
      ...(s.detailsNodeId ? { detailsNodeId: next } : {}),
      focusRequest: { id: next, n: focusSeq },
    });
    return next;
  },

  toDefinition: () => {
    const s = get();
    return flowToCanonical({ workflowId: s.workflowId, name: s.name, description: s.description }, s.nodes, s.edges);
  },

  save: async () => {
    const s = get();
    if (!s.nodes.length) {
      set({ notice: { kind: 'error', text: 'Add at least one node before saving.' } });
      return null;
    }
    set({ busy: 'saving' });
    try {
      const def = s.toDefinition();
      const record = s.workflowId ? await api.updateWorkflow(s.workflowId, def) : await api.createWorkflow(def);
      const shown = get().validation;
      set({
        workflowId: record.id,
        dirty: false,
        active: record.active !== false,
        // Saving does not reveal problems; it only refreshes the ones already shown by Validate / Run.
        validation: shown && record.validation ? keepShownIssues(shown, record.validation) : shown,
        notice: { kind: 'success', text: 'Saved.' },
      });
      if (typeof window !== 'undefined' && !window.location.pathname.endsWith(record.id)) {
        nav().replaceUrl(`/workflows/${record.id}`);
      }
      return record.id;
    } catch (err) {
      set({ notice: { kind: 'error', text: `Save failed: ${errorText(err)}` } });
      return null;
    } finally {
      set({ busy: null });
    }
  },

  validate: async () => {
    if (!get().nodes.length) return null;
    liveSeq += 1; // an explicit check supersedes any background one still in flight
    set({ busy: 'validating', liveValidating: false });
    try {
      const result = await api.validate(get().toDefinition());
      set({
        validation: result,
        bottomOpen: true,
        bottomTab: 'problems',
        notice: result.valid
          ? {
              kind: 'success',
              text: result.issues.length
                ? `Ready to run (${result.issues.length} warning${result.issues.length === 1 ? '' : 's'} to review).`
                : 'Workflow is valid and ready to run.',
            }
          : (() => {
              const n = result.issues.filter((i) => i.severity === 'error').length;
              return { kind: 'error' as const, text: `${n} problem${n === 1 ? '' : 's'} to fix before this workflow can run.` };
            })(),
      });
      return result;
    } catch (err) {
      set({ notice: { kind: 'error', text: `Validation failed: ${errorText(err)}` } });
      return null;
    } finally {
      set({ busy: null });
    }
  },

  liveValidate: async () => {
    // Problems are only shown after Validate or Run. While editing, the shown list is only *refreshed*:
    // a problem the user fixed disappears; new ones wait for the next Validate / Run.
    if (!get().validation) return;
    if (!get().nodes.length) {
      set({ validation: null });
      return;
    }
    const seq = ++liveSeq;
    set({ liveValidating: true });
    try {
      const result = await api.validate(get().toDefinition());
      if (seq === liveSeq && get().validation) set({ validation: keepShownIssues(get().validation!, result) });
    } catch {
      /* offline or backend asleep: keep the last result; the Validate button reports errors */
    } finally {
      if (seq === liveSeq) set({ liveValidating: false });
    }
  },

  prepareRun: async () => {
    if (get().busy || !get().nodes.length) return false;
    let id = get().workflowId;
    if (!id || get().dirty) {
      id = await get().save();
      if (!id) return false;
    }
    // Always re-check: credentials or server keys may have changed since the last save.
    let result: ValidationResult;
    try {
      result = await api.validate(get().toDefinition());
    } catch (err) {
      set({ notice: { kind: 'error', text: `Could not validate the workflow: ${errorText(err)}` } });
      return false;
    }
    set({ validation: result });
    if (!result.valid) {
      const n = result.issues.filter((i) => i.severity === 'error').length;
      set({ bottomOpen: true, bottomTab: 'problems', notice: { kind: 'error', text: `Fix ${n} problem${n === 1 ? '' : 's'} before running (see Problems).` } });
      return false;
    }
    return true;
  },

  run: async (input) => {
    // Guard against duplicate starts (double clicks, Run button + node button).
    if (get().busy || isRunActive(get().execution)) return false;
    if (!(await get().prepareRun())) return false;
    const id = get().workflowId!;
    set({ busy: 'starting' });
    try {
      const started = await api.run(id, input);
      set({ notice: { kind: 'info', text: 'Execution started.' } });
      await get().openExecution(started.execution_id);
      return true;
    } catch (err) {
      set({ notice: { kind: 'error', text: `Run failed: ${errorText(err)}` }, bottomOpen: true, bottomTab: 'problems' });
      if (err instanceof ApiError && Array.isArray(err.detail?.issues)) {
        set({ validation: { valid: false, issues: err.detail.issues, order: [], trigger_node_id: null } });
      }
      return false;
    } finally {
      set({ busy: null });
    }
  },

  cancel: async () => {
    const exec = get().execution;
    if (!exec) return;
    try {
      await api.cancelExecution(exec.id);
      set({ notice: { kind: 'info', text: 'Cancellation requested.' } });
    } catch (err) {
      set({ notice: { kind: 'error', text: `Cancel failed: ${errorText(err)}` } });
    }
  },

  decideApproval: async (decision, comment) => {
    const exec = get().execution;
    const approval = exec?.approval;
    if (!exec || !approval || approval.status !== 'pending') return false;
    try {
      await api.decideApproval(approval.id, decision, comment);
      set({ notice: { kind: 'info', text: decision === 'approve' ? 'Approved — the run continues.' : 'Rejected — the run continues on the rejected path.' } });
      await get().openExecution(exec.id);
      return true;
    } catch (err) {
      set({ notice: { kind: 'error', text: `Decision failed: ${errorText(err)}` } });
      if (exec) void get().openExecution(exec.id);
      return false;
    }
  },

  openExecution: async (executionId) => {
    get().pollController?.abort();
    const controller = new AbortController();
    // A different run: the console follows its progress again instead of a node picked in the previous run.
    const fresh = get().execution?.id !== executionId;
    set({ pollController: controller, bottomOpen: true, bottomTab: 'execution', ...(fresh ? { inspectedNodeId: null } : {}) });
    try {
      // Once the backend reports the execution, the run is no longer "starting": buttons switch to "Running…"
      // (duplicate starts stay blocked by isRunActive) instead of showing "Sending…" for the whole run.
      const final = await pollExecution(
        executionId,
        (detail) => set({ execution: detail, ...(get().busy === 'starting' ? { busy: null } : {}) }),
        { signal: controller.signal },
      );
      if (final) {
        await get().refreshHistory();
        const waiting = final.status === 'paused' && final.wait?.status === 'pending' ? final.wait : null;
        if (waiting) {
          const resumeAt = waiting.resume_at ? Date.parse(waiting.resume_at) : NaN;
          set({ notice: { kind: 'info', text: `Waiting until ${Number.isNaN(resumeAt) ? 'the wait ends' : new Date(resumeAt).toLocaleString()} — the run continues automatically.` } });
          // Look again when the wait is due (the backend resumes the same run by itself); long waits are
          // picked up whenever the run is opened again.
          const delay = (Number.isNaN(resumeAt) ? 0 : resumeAt - Date.now()) + 1500;
          if (delay < 30 * 60 * 1000) {
            setTimeout(() => {
              const current = get().execution;
              if (get().pollController === controller && current?.id === executionId && current.status === 'paused') {
                void get().openExecution(executionId);
              }
            }, Math.max(delay, 1000));
          }
          return;
        }
        set({
          notice:
            final.status === 'completed'
              ? { kind: 'success', text: 'Execution completed.' }
              : final.status === 'failed'
                ? { kind: 'error', text: `Execution failed: ${final.error?.message || 'see node details'}` }
                : final.status === 'paused'
                  ? { kind: 'info', text: `Waiting for approval: ${final.approval?.title || 'a person must decide'}.` }
                  : { kind: 'info', text: `Execution ${final.status}.` },
        });
        const failedNode = final.nodes.find((n) => n.status === 'failed');
        if (failedNode) set({ inspectedNodeId: failedNode.node_id });
      }
    } catch (err) {
      set({ notice: { kind: 'error', text: `Could not load execution: ${errorText(err)}` } });
    }
  },

  refreshHistory: async () => {
    const id = get().workflowId;
    if (!id) return;
    try {
      set({ executions: await api.listExecutions(id) });
    } catch {
      /* history is non-critical */
    }
  },

  setBottom: (open, tab) => set({ bottomOpen: open, ...(tab ? { bottomTab: tab } : {}) }),
  inspectNode: (id) => set({ inspectedNodeId: id, bottomOpen: true, bottomTab: 'execution' }),
  setNotice: (n) => set({ notice: n }),

  setActive: async (active: boolean) => {
    const id = get().workflowId;
    if (!id) {
      set({ notice: { kind: 'error', text: 'Save the workflow before activating it.' } });
      return;
    }
    try {
      const summary = await api.setActive(id, active);
      set({
        active: summary.active !== false,
        notice: { kind: 'success', text: active ? 'Workflow activated: webhook and form triggers are live.' : 'Workflow deactivated: automatic triggers are paused.' },
      });
    } catch (err) {
      set({ notice: { kind: 'error', text: `Could not change activation: ${errorText(err)}` } });
    }
  },
}));

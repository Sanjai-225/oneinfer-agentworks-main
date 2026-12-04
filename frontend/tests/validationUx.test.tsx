/* Validation UX (field-level problems, live checks), node-to-node navigation and the run timeline. */

import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import ExecutionPanel, { groupIssues, runProgress } from '@/components/editor/ExecutionPanel';
import NodeConfigPanel from '@/components/editor/NodeConfigPanel';
import { isTypingTarget } from '@/components/editor/WorkflowEditor';
import { api } from '@/lib/api';
import { canonicalToFlow, executionOrder, issuesForField, neighbourNode } from '@/lib/workflowMapping';
import { useEditorStore } from '@/store/editorStore';
import type { ValidationIssue } from '@/types/workflow';

import { definition, demoDefinition, execution } from './fixtures';

const httpDef = definition({
  operation_id: 'http.request',
  label: 'HTTP Request',
  category: 'tools_utilities',
  ui_fields: [
    { key: 'method', label: 'Method', widget: 'select', options: ['GET', 'POST'] },
    { key: 'url', label: 'URL', widget: 'expression', required: true },
  ],
});
const registry = [
  definition({ operation_id: 'core.manual_trigger', category: 'triggers', is_trigger: true, ports_in: [] }),
  definition({ operation_id: 'core.if', ports_out: ['true', 'false'] }),
  httpDef,
  definition({ operation_id: 'core.end', ports_out: [] }),
];

function load(issues: ValidationIssue[] = []) {
  const { nodes, edges } = canonicalToFlow(demoDefinition);
  useEditorStore.setState({
    nodes,
    edges,
    registry,
    registryByOp: Object.fromEntries(registry.map((d) => [d.operation_id, d])),
    workflowId: 'wf_1',
    validation: { valid: !issues.some((i) => i.severity === 'error'), issues, order: [], trigger_node_id: 'trigger' },
  });
}

beforeEach(() => {
  vi.spyOn(api, 'outputFields').mockResolvedValue({ nodes: {} } as any);
});

afterEach(() => {
  useEditorStore.setState({ nodes: [], edges: [], selectedNodeId: null, detailsNodeId: null, validation: null, execution: null, inspectedNodeId: null, focusRequest: null });
  vi.restoreAllMocks();
});

describe('run order and navigation helpers', () => {
  it('orders nodes as they run, ties broken left to right then top to bottom', () => {
    const { nodes, edges } = canonicalToFlow(demoDefinition);
    // http (y -80) comes before end (y 80): both after the If, same column.
    expect(executionOrder(nodes, edges)).toEqual(['trigger', 'check', 'http', 'end']);
  });

  it('puts disconnected and looping nodes last instead of dropping them', () => {
    const nodes = [
      { id: 'a', position: { x: 0, y: 0 } },
      { id: 'b', position: { x: 100, y: 0 } },
      { id: 'c', position: { x: 200, y: 0 } },
      { id: 'lonely', position: { x: -50, y: 300 } },
    ];
    const edges = [{ source: 'a', target: 'b' }, { source: 'b', target: 'c' }, { source: 'c', target: 'b' }];
    expect(executionOrder(nodes, edges)).toEqual(['lonely', 'a', 'b', 'c']);
  });

  it('steps forward and backward, wrapping around', () => {
    const order = ['a', 'b', 'c'];
    expect(neighbourNode(order, 'a', 1)).toBe('b');
    expect(neighbourNode(order, 'a', -1)).toBe('c');
    expect(neighbourNode(order, 'c', 1)).toBe('a');
    expect(neighbourNode(['only'], 'only', 1)).toBeNull();
  });

  it('matches problems to the editor field they belong to', () => {
    const issues = [{ field: 'fields[1].name' }, { field: 'fields' }, { field: 'fieldset' }, { field: 'auth.type' }, { field: null }];
    expect(issuesForField(issues, 'fields')).toHaveLength(2);
    expect(issuesForField(issues, 'auth.type')).toHaveLength(1);
    expect(issuesForField(issues, 'auth.credential_id')).toHaveLength(0);
  });

  it('never steals arrow keys from text inputs', () => {
    const input = document.createElement('input');
    const div = document.createElement('div');
    expect(isTypingTarget(input)).toBe(true);
    expect(isTypingTarget(div)).toBe(false);
  });
});

describe('node configuration panel', () => {
  it('shows each problem under its own field, with a count on the Parameters tab', () => {
    load([
      { category: 'SCHEMA_VALIDATION', code: 'config.required', severity: 'error', node_id: 'http', field: 'url', field_label: 'URL', message: 'URL is required.', suggestion: 'Fix it' },
      { category: 'GRAPH_VALIDATION', code: 'graph.unreachable', severity: 'error', node_id: 'http', message: 'not connected to the trigger', suggestion: 'Connect it' },
    ]);
    useEditorStore.setState({ selectedNodeId: 'http' });
    render(<NodeConfigPanel />);
    const urlField = document.querySelector('[data-field="url"]') as HTMLElement;
    expect(urlField).toHaveAttribute('data-invalid', 'true');
    expect(within(urlField).getByText('URL is required.')).toBeInTheDocument();
    // Graph problems have no field: they stay in the node header.
    expect(within(screen.getByLabelText('Node problems')).getByText(/not connected to the trigger/)).toBeInTheDocument();
    expect(screen.getByTestId('parameter-error-count')).toHaveTextContent('1');
  });

  it('has no free-text Description field', () => {
    load();
    useEditorStore.setState({ selectedNodeId: 'http' });
    render(<NodeConfigPanel />);
    expect(screen.queryByText('Description')).toBeNull();
  });

  it('moves to the next and previous node without closing the panel', () => {
    load();
    useEditorStore.setState({ selectedNodeId: 'trigger' });
    render(<NodeConfigPanel />);
    expect(within(screen.getByTestId('node-stepper')).getByText('1 / 4')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Next node'));
    expect(useEditorStore.getState().selectedNodeId).toBe('check');
    expect(within(screen.getByTestId('node-stepper')).getByText('2 / 4')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Previous node'));
    fireEvent.click(screen.getByLabelText('Previous node'));
    expect(useEditorStore.getState().selectedNodeId).toBe('end'); // wraps around
    // The canvas is asked to bring the node into view, and React Flow's selection follows.
    expect(useEditorStore.getState().focusRequest?.id).toBe('end');
    expect(useEditorStore.getState().nodes.find((n) => n.id === 'end')?.selected).toBe(true);
  });

  it('in the expanded view, navigation switches the expanded node too', () => {
    load();
    useEditorStore.setState({ selectedNodeId: 'check', detailsNodeId: 'check' });
    useEditorStore.getState().navigateNode(1);
    expect(useEditorStore.getState().detailsNodeId).toBe('http');
  });
});

describe('live validation', () => {
  it('replaces the result silently and ignores responses that arrive out of order', async () => {
    load();
    let resolveFirst: (v: any) => void = () => {};
    const first = new Promise((r) => (resolveFirst = r));
    const spy = vi
      .spyOn(api, 'validate')
      .mockImplementationOnce(() => first as any)
      .mockResolvedValueOnce({ valid: true, issues: [], order: [], trigger_node_id: 'trigger' } as any);
    const p1 = useEditorStore.getState().liveValidate();
    const p2 = useEditorStore.getState().liveValidate();
    await p2;
    resolveFirst({ valid: false, issues: [{ category: 'GRAPH_VALIDATION', severity: 'error', message: 'stale' }], order: [], trigger_node_id: null });
    await p1;
    expect(spy).toHaveBeenCalledTimes(2);
    const st = useEditorStore.getState();
    expect(st.validation?.valid).toBe(true); // the stale (older) answer did not win
    expect(st.notice).toBeNull();
    expect(st.liveValidating).toBe(false);
  });

  it('save says "Saved." without any version number', async () => {
    load();
    useEditorStore.setState({ workflowId: null });
    vi.spyOn(api, 'createWorkflow').mockResolvedValue({ id: 'wf_9', active: true, validation: { valid: true, issues: [], order: [], trigger_node_id: null } } as any);
    await act(async () => {
      await useEditorStore.getState().save();
    });
    expect(useEditorStore.getState().notice?.text).toBe('Saved.');
    expect(JSON.stringify(useEditorStore.getState().toDefinition())).not.toMatch(/"version"/);
  });
});

describe('problems list', () => {
  it('groups problems by node in run order, workflow-level first', () => {
    const issues = [
      { category: 'X', severity: 'error', node_id: 'b', message: '1' },
      { category: 'X', severity: 'error', node_id: null, message: '2' },
      { category: 'X', severity: 'warning', node_id: 'a', message: '3' },
      { category: 'X', severity: 'error', node_id: 'b', message: '4' },
    ] as any;
    expect(groupIssues(issues, ['a', 'b']).map((g) => [g.nodeId, g.issues.map((i) => i.message)])).toEqual([
      [null, ['2']],
      ['a', ['3']],
      ['b', ['1', '4']],
    ]);
  });
});

describe('execution timeline', () => {
  const running = () =>
    execution('running', [
      { node_id: 'a', label: 'Start', status: 'success', duration_ms: 3 },
      { node_id: 'b', label: 'Fetch', status: 'running' },
      { node_id: 'c', label: 'Skipped one', status: 'skipped' },
      { node_id: 'd', label: 'Finish', status: 'pending' },
    ]);

  it('counts progress per outcome', () => {
    expect(runProgress(running().nodes)).toEqual({ total: 4, done: 2, success: 1, failed: 0, skipped: 1, running: 1 });
  });

  it('follows the running step while the run is active, until a step is picked', () => {
    useEditorStore.setState({ execution: running(), inspectedNodeId: null, bottomOpen: true, bottomTab: 'execution' });
    render(<ExecutionPanel />);
    const timeline = within(screen.getByLabelText('Run results'));
    expect(screen.getByText('following the run')).toBeInTheDocument();
    expect(timeline.getByText('Fetch').closest('button')).toHaveAttribute('aria-current', 'true');
    expect(screen.getByTestId('run-progress')).toHaveAttribute('aria-label', '2 of 4 steps finished');
    expect(document.querySelector('[data-step="b"]')).toHaveAttribute('data-status', 'running');
    fireEvent.click(timeline.getByText('Start'));
    expect(timeline.getByText('Start').closest('button')).toHaveAttribute('aria-current', 'true');
    fireEvent.click(screen.getByTestId('follow-run'));
    expect(useEditorStore.getState().inspectedNodeId).toBeNull();
  });

  it('opening a different run follows it again', async () => {
    useEditorStore.setState({ execution: running(), inspectedNodeId: 'a' });
    vi.spyOn(api, 'getExecution').mockResolvedValue({ ...running(), id: 'exe_2', status: 'completed' } as any);
    vi.spyOn(api, 'listExecutions').mockResolvedValue([] as any);
    await act(async () => {
      await useEditorStore.getState().openExecution('exe_2');
    });
    expect(useEditorStore.getState().inspectedNodeId).not.toBe('a');
  });
});

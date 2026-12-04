/* Problems only on Validate / Run, short node names, and the AI Designer panel (conversation, reply, Undo). */

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import ChatPanel from '@/components/ChatPanel';
import NodeLibrary from '@/components/editor/NodeLibrary';
import { keepPositions } from '@/components/editor/WorkflowEditor';
import { api } from '@/lib/api';
import { keepShownIssues, useEditorStore } from '@/store/editorStore';
import type { ValidationIssue, ValidationResult, WorkflowDefinition } from '@/types/workflow';

import { definition, demoDefinition } from './fixtures';

beforeAll(() => {
  (Element.prototype as any).scrollTo = () => undefined;
});

afterEach(() => {
  vi.restoreAllMocks();
  useEditorStore.setState({ nodes: [], edges: [], validation: null, workflowId: null, registry: [], registryByOp: {} });
});

const issue = (code: string, node_id: string, message = code, severity: 'error' | 'warning' = 'error'): ValidationIssue =>
  ({ category: 'GRAPH_VALIDATION', code, node_id, message, severity }) as ValidationIssue;
const result = (issues: ValidationIssue[]): ValidationResult => ({ valid: !issues.some((i) => i.severity === 'error'), issues, order: [], trigger_node_id: null });

describe('problems appear only on Validate / Run', () => {
  it('a refresh removes fixed problems, updates wording, and never adds new ones', () => {
    const shown = result([issue('graph.unreachable', 'a'), issue('config.required', 'b', 'URL is required.')]);
    const fresh = result([issue('config.required', 'b', 'URL is still required.'), issue('graph.unreachable', 'new_node')]);
    const next = keepShownIssues(shown, fresh);
    expect(next.issues.map((i) => [i.node_id, i.message])).toEqual([['b', 'URL is still required.']]);
    expect(next.unshown_errors).toBe(1); // the new node's problem waits for the next Validate / Run
    expect(next.error_count).toBe(1);
  });

  it('opening a workflow shows no problems, and editing does not check anything until Validate', async () => {
    vi.spyOn(api, 'getWorkflow').mockResolvedValue({ id: 'wf_1', active: true, definition: demoDefinition,
      validation: result([issue('graph.unreachable', 'http')]) } as any);
    vi.spyOn(api, 'listExecutions').mockResolvedValue([]);
    const validate = vi.spyOn(api, 'validate');
    await useEditorStore.getState().loadWorkflow('wf_1');
    expect(useEditorStore.getState().validation).toBeNull();
    await useEditorStore.getState().liveValidate();
    expect(validate).not.toHaveBeenCalled();
  });
});

describe('AI Designer updates keep the layout', () => {
  const def = (ids: string[]): WorkflowDefinition => ({ ...demoDefinition, nodes: ids.map((id) => ({ id, type: 't', label: id, config: {} })), edges: [] });
  it('keeps positions when every node already exists, re-lays out when nodes were added', () => {
    const current = [{ id: 'a', position: { x: 5, y: 6 } }, { id: 'b', position: { x: 300, y: 0 } }];
    expect(keepPositions(def(['a', 'b']), current).nodes.map((n) => n.ui?.position)).toEqual([{ x: 5, y: 6 }, { x: 300, y: 0 }]);
    expect(keepPositions(def(['a', 'c']), current).nodes.every((n) => !n.ui?.position)).toBe(true);
  });
});

describe('node library', () => {
  it('lists short names without a "trigger" tag', () => {
    const defs = [definition({ operation_id: 'core.manual_trigger', label: 'Click', category: 'triggers', is_trigger: true })];
    useEditorStore.setState({ registry: defs, categories: ['triggers'] });
    render(<NodeLibrary />);
    const item = screen.getByTestId('library-core.manual_trigger');
    expect(within(item).getByText('Click')).toBeInTheDocument();
    expect(within(item).queryByText(/^trigger$/i)).toBeNull();
  });
});

describe('AI Designer panel', () => {
  const reply = {
    ...demoDefinition,
    workflow_name: 'Invoice approval',
    mode: 'update',
    design: { goal: 'Approve large invoices', trigger: '', requirements: [{ id: 'R1', text: 'Approve invoices over 1000', nodes: [] }],
      settings: [{ name: 'approval_limit', value: 1000, why: '' }], assumptions: [], limitations: [] },
    requirement_coverage: [{ requirement_id: 'R1', description: 'Approve invoices over 1000', status: 'covered', evidence: [], explanation: '' }],
    execution_readiness: { executable: true, issues: [] },
  };

  it('is called "AI Designer", has no example suggestions, and starts with a short intro', () => {
    render(<ChatPanel onWorkflowGenerated={() => undefined} />);
    expect(screen.getByRole('heading', { name: 'AI Designer' })).toBeInTheDocument();
    expect(screen.queryByText(/AI Workflow Designer/)).toBeNull();
    expect(screen.queryByText(/ready-to-run/i)).toBeNull();
    expect(screen.getByTestId('designer-empty')).toHaveTextContent('What do you want to automate?');
  });

  it('sends the conversation and the canvas, shows what was covered, and can undo', async () => {
    const generate = vi.spyOn(api, 'generate').mockResolvedValue(reply as any);
    const applied = vi.fn();
    const restored = vi.fn();
    const canvas = { ...demoDefinition, workflow_name: 'Before' };
    render(<ChatPanel onWorkflowGenerated={applied} getCurrent={() => canvas} onRestore={restored} />);
    const box = screen.getByLabelText('Describe your workflow');
    expect(box).toHaveAttribute('placeholder', 'Describe a change, or a new workflow…');

    fireEvent.change(box, { target: { value: 'Invoices over 1000 need approval' } });
    await act(async () => fireEvent.keyDown(box, { key: 'Enter' }));
    await waitFor(() => expect(screen.getByTestId('designer-reply')).toBeInTheDocument());
    expect(generate).toHaveBeenLastCalledWith('Invoices over 1000 need approval', { history: [], currentWorkflow: canvas });
    expect(applied).toHaveBeenCalledWith(reply);
    const card = screen.getByTestId('designer-reply');
    expect(card).toHaveTextContent('Invoice approval');
    expect(card).toHaveTextContent('Updated');
    expect(card).toHaveTextContent('Approve invoices over 1000');
    expect(card).toHaveTextContent('approval_limit: 1000');
    expect(card).toHaveTextContent('Ready to run');

    fireEvent.change(box, { target: { value: 'Also include the vendor' } });
    await act(async () => fireEvent.keyDown(box, { key: 'Enter' }));
    await waitFor(() => expect(generate).toHaveBeenCalledTimes(2));
    expect(generate).toHaveBeenLastCalledWith('Also include the vendor', { history: ['Invoices over 1000 need approval'], currentWorkflow: canvas });

    await waitFor(() => expect(screen.getAllByTestId('designer-reply')).toHaveLength(2));
    fireEvent.click(within(screen.getAllByTestId('designer-reply')[0]).getByText('Undo'));
    expect(restored).toHaveBeenCalledWith(canvas);
    expect(within(screen.getAllByTestId('designer-reply')[0]).getByText('Undone')).toBeInTheDocument();
  });

  it('treats a lone starting node as an empty workflow (new design, nothing to update)', async () => {
    const generate = vi.spyOn(api, 'generate').mockResolvedValue(reply as any);
    const lone = { ...demoDefinition, nodes: demoDefinition.nodes.slice(0, 1), edges: [] };
    render(<ChatPanel onWorkflowGenerated={() => undefined} getCurrent={() => lone} onRestore={() => undefined} />);
    const box = screen.getByLabelText('Describe your workflow');
    expect(box).toHaveAttribute('placeholder', 'Describe what you want to automate…');
    fireEvent.change(box, { target: { value: 'Summarize texts' } });
    await act(async () => fireEvent.keyDown(box, { key: 'Enter' }));
    await waitFor(() => expect(generate).toHaveBeenCalledWith('Summarize texts', { history: [], currentWorkflow: null }));
  });

  it('shows errors from the designer as an alert', async () => {
    vi.spyOn(api, 'generate').mockRejectedValue(new Error('Gemini is busy, try again.'));
    render(<ChatPanel onWorkflowGenerated={() => undefined} />);
    const box = screen.getByLabelText('Describe your workflow');
    fireEvent.change(box, { target: { value: 'Summarize texts' } });
    await act(async () => fireEvent.click(screen.getByLabelText('Send')));
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Gemini is busy, try again.'));
  });
});

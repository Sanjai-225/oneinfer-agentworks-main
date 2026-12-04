/* Expanded node view: Input panel (real vs expected data, draggable references), Output panel states,
 * reference previews under mapped fields, and dropping a field into a parameter. */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ExpressionInput, FIELD_DRAG_MIME, ReferenceStrip } from '@/components/editor/fields';
import NodeDetailsView, { InputPanel, OutputPanel } from '@/components/editor/NodeDetailsView';
import { api } from '@/lib/api';
import { previewReference, referencesIn } from '@/lib/dataView';
import { canonicalToFlow } from '@/lib/workflowMapping';
import { useEditorStore } from '@/store/editorStore';
import type { WorkflowDefinition } from '@/types/workflow';

import { definition, execution } from './fixtures';

const wf: WorkflowDefinition = {
  schema_version: 2,
  workflow_id: 'wf_1',
  workflow_name: 'Chat summary',
  description: '',
  nodes: [
    { id: 'chat_trigger_1', type: 'chat_trigger', operation: 'core.chat_trigger', label: 'Chat', config: {}, inputs: {}, on_error: 'fail', ui: { position: { x: 0, y: 0 } } },
    { id: 'set_1', type: 'set_variable', operation: 'core.set', label: 'Prepare', config: { fields: [] }, inputs: {}, on_error: 'fail', ui: { position: { x: 300, y: 0 } } },
    { id: 'end_1', type: 'end', operation: 'core.end', label: 'End', config: {}, inputs: {}, on_error: 'fail', ui: { position: { x: 600, y: 0 } } },
  ],
  edges: [
    { id: 'e1', source: 'chat_trigger_1', target: 'set_1', source_port: 'main', target_port: 'main', label: null },
    { id: 'e2', source: 'set_1', target: 'end_1', source_port: 'main', target_port: 'main', label: null },
  ],
  start_nodes: [],
  end_nodes: [],
};

const registryByOp = {
  'core.chat_trigger': definition({ operation_id: 'core.chat_trigger', category: 'triggers', is_trigger: true, ports_in: [] }),
  'core.set': definition({ operation_id: 'core.set', category: 'data_operations' }),
  'core.end': definition({ operation_id: 'core.end', ports_out: [] }),
};

const original = useEditorStore.getState();

beforeEach(() => {
  const { nodes, edges } = canonicalToFlow(wf);
  useEditorStore.setState({ nodes, edges, registryByOp, execution: null, detailsNodeId: null });
  vi.spyOn(api, 'outputFields').mockResolvedValue({
    nodes: {
      chat_trigger_1: { source: 'schema', fields: [{ path: '.message', expr: '{{nodes.chat_trigger_1.output.message}}' }, { path: '.submitted_at', expr: '' }] },
      set_1: { source: 'config', fields: [{ path: '.prompt', expr: '{{nodes.set_1.output.prompt}}' }] },
    },
  });
});

afterEach(() => {
  useEditorStore.setState({ nodes: original.nodes, edges: original.edges, registryByOp: original.registryByOp, execution: null, detailsNodeId: null });
  vi.restoreAllMocks();
});

describe('Input panel', () => {
  it('shows expected fields (clearly labelled) before the first run, draggable as references', async () => {
    render(<InputPanel nodeId="end_1" />);
    expect(screen.getByTestId('input-source-set_1')).toHaveTextContent('connected');
    expect(screen.getByTestId('input-source-chat_trigger_1')).toHaveTextContent('earlier');
    await waitFor(() => expect(screen.getByTestId('drag-{{nodes.set_1.output.prompt}}')).toBeInTheDocument());
    expect(screen.getAllByText(/Not run yet/).length).toBeGreaterThan(0);
  });

  it('shows real output values after a run, with nested fields draggable', async () => {
    useEditorStore.setState({
      execution: execution('completed', [
        { node_id: 'chat_trigger_1', status: 'success', output: { message: 'Summarize this', user: { name: 'John', email: 'john@example.com' } } },
        { node_id: 'set_1', status: 'success', output: { prompt: 'Summarize: Summarize this' } },
      ]),
    });
    render(<InputPanel nodeId="set_1" />);
    expect(screen.getByText('"Summarize this"')).toBeInTheDocument();
    const email = screen.getByTestId('drag-{{nodes.chat_trigger_1.output.user.email}}');
    const setData = vi.fn();
    fireEvent.dragStart(email, { dataTransfer: { setData, effectAllowed: '' } });
    expect(setData).toHaveBeenCalledWith(FIELD_DRAG_MIME, '{{nodes.chat_trigger_1.output.user.email}}');
  });

  it('explains that triggers have no input', () => {
    render(<InputPanel nodeId="chat_trigger_1" />);
    expect(screen.getByText(/Triggers start the workflow/)).toBeInTheDocument();
  });
});

describe('Output panel', () => {
  it('asks for a run when there is no execution data', () => {
    render(<OutputPanel nodeId="set_1" />);
    expect(screen.getByText(/Run the workflow to see this node/)).toBeInTheDocument();
  });

  it('shows the output of a successful node and the error of a failed one', () => {
    useEditorStore.setState({ execution: execution('failed', [
      { node_id: 'set_1', status: 'success', output: { prompt: 'hello' } },
      { node_id: 'end_1', status: 'failed', error: { category: 'MISSING_INPUT', message: 'boom', suggestion: 'fix it' } as any },
    ]) });
    const { unmount } = render(<OutputPanel nodeId="set_1" />);
    expect(screen.getByText('"hello"')).toBeInTheDocument();
    unmount();
    render(<OutputPanel nodeId="end_1" />);
    expect(screen.getByTestId('output-error')).toHaveTextContent('MISSING_INPUT: boom');
  });
});

describe('Node details view', () => {
  it('opens from the store with Input, Parameters and Output columns and closes with Escape', async () => {
    useEditorStore.setState({ detailsNodeId: 'set_1' });
    render(<NodeDetailsView />);
    expect(screen.getByRole('region', { name: 'Input data' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Parameters' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Output data' })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: 'Escape' });
    await waitFor(() => expect(useEditorStore.getState().detailsNodeId).toBeNull());
  });
});

describe('mapped values', () => {
  it('previews references against the latest run', () => {
    const outputs = { chat_trigger_1: { message: 'hi', items: [{ id: 7 }] } };
    expect(referencesIn('Say {{trigger.message}} and {{nodes.chat_trigger_1.output.items[0].id}}')).toHaveLength(2);
    expect(previewReference('{{trigger.message}}', outputs, 'chat_trigger_1')).toMatchObject({ state: 'value', value: 'hi' });
    expect(previewReference('{{nodes.chat_trigger_1.output.items[0].id}}', outputs, null)).toMatchObject({ state: 'value', value: 7 });
    expect(previewReference('{{nodes.chat_trigger_1.output.nope}}', outputs, null).state).toBe('missing');
    expect(previewReference('{{nodes.set_1.output.x}}', outputs, null).state).toBe('not_run');
    expect(previewReference('{{input.x}}', outputs, null).state).toBe('dynamic');
  });

  it('shows a chip per reference under a mapped field', () => {
    useEditorStore.setState({ execution: execution('completed', [{ node_id: 'chat_trigger_1', status: 'success', output: { message: 'hi' } }]) });
    render(<ReferenceStrip text="Summarize: {{trigger.message}} / {{nodes.set_1.output.prompt}}" />);
    const strip = screen.getByTestId('reference-strip');
    expect(strip).toHaveTextContent('trigger › message= hi');
    expect(strip).toHaveTextContent('not run yet');
  });

  it('dropping a field keeps the existing text and inserts the reference at the caret', async () => {
    const onChange = vi.fn();
    render(<ExpressionInput ariaLabel="Recipient" value="To: " onChange={onChange} />);
    const input = screen.getByLabelText('Recipient') as HTMLInputElement;
    input.setSelectionRange(4, 4);
    fireEvent.drop(input, { dataTransfer: { getData: (t: string) => (t === FIELD_DRAG_MIME ? '{{nodes.chat_trigger_1.output.user.email}}' : '') } });
    await waitFor(() => expect(onChange).toHaveBeenCalledWith('To: {{nodes.chat_trigger_1.output.user.email}}'));
  });
});

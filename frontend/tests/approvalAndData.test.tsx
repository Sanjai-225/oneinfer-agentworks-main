/* Human Approval card, polling that settles on `paused`, and the JSON / Table / Schema data viewer. */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApprovalCard } from '@/components/editor/ApprovalCard';
import { DataViewer } from '@/components/editor/data/DataViewer';
import { FIELD_DRAG_MIME } from '@/components/editor/fields';
import { api, pollExecution } from '@/lib/api';
import { nodeExpression, pathSegment, schemaOf, skeletonFromPaths, tableOf } from '@/lib/dataView';
import { useEditorStore } from '@/store/editorStore';
import type { ApprovalInfo, ExecutionDetail } from '@/types/workflow';

const approval: ApprovalInfo = {
  id: 'apr_1', execution_id: 'exe_1', workflow_id: 'wf_1', node_id: 'approval_1', status: 'pending',
  title: 'Refund Ada?', description: 'Amount: 120', data: { customer: 'Ada', amount: 120 },
  comment: null, decided_by: null, decided_at: null, created_at: null,
};

const original = useEditorStore.getState();
afterEach(() => {
  useEditorStore.setState({ decideApproval: original.decideApproval, execution: null, openExecution: original.openExecution });
  vi.restoreAllMocks();
});

describe('ApprovalCard', () => {
  it('shows the request and sends the decision with the comment', async () => {
    const decide = vi.fn().mockResolvedValue(true);
    useEditorStore.setState({ decideApproval: decide });
    render(<ApprovalCard approval={approval} />);
    expect(screen.getByText('Refund Ada?')).toBeInTheDocument();
    expect(screen.getByText('Amount: 120')).toBeInTheDocument();
    expect(screen.getByText('"Ada"')).toBeInTheDocument(); // review data rendered by the data viewer
    fireEvent.change(screen.getByLabelText('Approval comment'), { target: { value: 'ok' } });
    fireEvent.click(screen.getByTestId('approval-approve'));
    await waitFor(() => expect(decide).toHaveBeenCalledWith('approve', 'ok'));
  });

  it('shows the recorded decision once decided', () => {
    render(<ApprovalCard approval={{ ...approval, status: 'rejected', decided_by: 'ops@example.com', comment: 'Too high' }} />);
    expect(screen.getByTestId('approval-decided')).toHaveTextContent('Rejected by ops@example.com');
    expect(screen.queryByTestId('approval-approve')).not.toBeInTheDocument();
  });

  it('store.decideApproval calls the backend and resumes polling the same execution', async () => {
    const decideApi = vi.spyOn(api, 'decideApproval').mockResolvedValue({ ...approval, status: 'approved' });
    const open = vi.fn().mockResolvedValue(undefined);
    useEditorStore.setState({ execution: { id: 'exe_1', status: 'paused', approval } as ExecutionDetail, openExecution: open });
    expect(await useEditorStore.getState().decideApproval('reject', ' no ')).toBe(true);
    expect(decideApi).toHaveBeenCalledWith('apr_1', 'reject', ' no ');
    expect(open).toHaveBeenCalledWith('exe_1');
  });
});

describe('pollExecution', () => {
  it('stops polling when the run pauses for approval', async () => {
    const statuses = ['running', 'paused', 'completed'];
    const fetcher = vi.fn(async () => ({ id: 'exe_1', status: statuses.shift() }) as ExecutionDetail);
    const final = await pollExecution('exe_1', () => {}, { intervalMs: 1, fetcher });
    expect(final?.status).toBe('paused');
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
});

describe('data helpers', () => {
  it('builds expressions the backend parser accepts', () => {
    expect(nodeExpression('chat_trigger_1', ['user', 'email'])).toBe('{{nodes.chat_trigger_1.output.user.email}}');
    expect(nodeExpression('set_1', ['items', 0, 'id'])).toBe('{{nodes.set_1.output.items[0].id}}');
    expect(nodeExpression('set_1', ['first name'])).toBe('{{nodes.set_1.output["first name"]}}');
    expect(nodeExpression('set_1', [])).toBe('{{nodes.set_1.output}}');
    expect(pathSegment('a]b')).toBeNull();
  });

  it('derives a schema with merged array elements and every type seen', () => {
    const rows = schemaOf({ message: 'hi', user: { name: 'J', email: 'j@x' }, items: [{ id: 1 }, { id: null }] });
    const byPath = Object.fromEntries(rows.map((r) => [r.path, r.types]));
    expect(byPath).toMatchObject({
      message: ['string'], user: ['object'], 'user.name': ['string'], 'user.email': ['string'],
      items: ['array'], 'items[]': ['object'], 'items[].id': ['number', 'null'],
    });
  });

  it('turns arrays of objects into tables and handles other shapes', () => {
    expect(tableOf([{ a: 1 }, { a: 2, b: 'x' }])).toMatchObject({ kind: 'records', columns: ['a', 'b'] });
    expect(tableOf({ items: [{ id: 1 }] })).toMatchObject({ kind: 'records', columns: ['id'] });
    expect(tableOf({ a: 1, b: 2 })).toMatchObject({ kind: 'keyvalue', rows: [{ key: 'a', value: 1 }, { key: 'b', value: 2 }] });
    expect(tableOf([1, 2]).kind).toBe('values');
    expect(tableOf('x').kind).toBe('scalar');
  });

  it('builds a skeleton from inferred field paths', () => {
    expect(skeletonFromPaths(['.message', '.user.email', '.items[0].id'])).toEqual({ message: null, user: { email: null }, items: [{ id: null }] });
  });
});

describe('DataViewer', () => {
  const value = { message: 'Summarize this', user: { name: 'John', email: 'john@example.com' }, items: [{ id: 1 }, { id: 2 }] };

  it('renders a tree whose keys drag the right expressions, including nested and array paths', () => {
    render(<DataViewer value={value} nodeId="chat_trigger_1" expandDepth={3} />);
    const email = screen.getByTestId('drag-{{nodes.chat_trigger_1.output.user.email}}');
    const setData = vi.fn();
    fireEvent.dragStart(email, { dataTransfer: { setData, effectAllowed: '' } });
    expect(setData).toHaveBeenCalledWith(FIELD_DRAG_MIME, '{{nodes.chat_trigger_1.output.user.email}}');
    expect(screen.getByTestId('drag-{{nodes.chat_trigger_1.output.items[1].id}}')).toBeInTheDocument();
    expect(screen.getByText('"john@example.com"')).toBeInTheDocument();
  });

  it('switches to table and schema views', () => {
    render(<DataViewer value={value.items} />);
    fireEvent.click(screen.getByRole('tab', { name: 'table' }));
    expect(screen.getByTestId('data-table')).toHaveTextContent('id');
    fireEvent.click(screen.getByRole('tab', { name: 'schema' }));
    expect(screen.getByTestId('data-schema')).toHaveTextContent('[].id');
  });

  it('labels expected (not yet run) fields and never shows fabricated values', () => {
    render(<DataViewer value={skeletonFromPaths(['.message'])} nodeId="n1" expected />);
    expect(screen.getByText(/not run yet/)).toBeInTheDocument();
    expect(screen.getByText('expected')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'table' }));
    expect(screen.getByText('Run the workflow to see values in a table.')).toBeInTheDocument();
  });
});

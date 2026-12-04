/* Wait node (paused-run banner, re-check when due) and Code node (Python editor, data references as Python). */

import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { WaitBanner } from '@/components/editor/ExecutionPanel';
import { CodeEditor, FIELD_DRAG_MIME, referenceToPython, useInsertTarget } from '@/components/editor/fields';
import { api } from '@/lib/api';
import { useEditorStore } from '@/store/editorStore';
import type { ExecutionDetail, WaitInfo } from '@/types/workflow';

const wait: WaitInfo = {
  node_id: 'wait_1', status: 'pending', resume_at: '2026-12-01T09:00:00Z', created_at: null, fired_at: null,
};

function execution(status: ExecutionDetail['status'], waitInfo: WaitInfo | null): ExecutionDetail {
  return {
    id: 'exe_1', workflow_id: 'wf_1', status, trigger_type: 'manual', created_at: null,
    started_at: null, finished_at: null, duration_ms: null, error: null, correlation_id: 'c', input: {}, output: null,
    nodes: [], logs: [], approval: null, wait: waitInfo,
  } as unknown as ExecutionDetail;
}

const original = useEditorStore.getState();
afterEach(() => {
  useEditorStore.setState({ execution: null, openExecution: original.openExecution, notice: null });
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('referenceToPython', () => {
  it('turns data references into Python accessors', () => {
    expect(referenceToPython('{{nodes.set_1.output.items[0].id}}')).toBe('nodes["set_1"]["items"][0]["id"]');
    expect(referenceToPython('{{nodes.set_1.output}}')).toBe('nodes["set_1"]');
    expect(referenceToPython('{{input.customer.email}}')).toBe('input["customer"]["email"]');
    expect(referenceToPython('{{ trigger["first name"] }}')).toBe('trigger["first name"]');
    expect(referenceToPython('{{item.price}}')).toBe('item["price"]');
  });

  it('leaves anything else unchanged', () => {
    expect(referenceToPython('total = 1')).toBe('total = 1');
    expect(referenceToPython('{{workflow.id}}')).toBe('{{workflow.id}}');
    expect(referenceToPython('Hi {{input.name}}')).toBe('Hi {{input.name}}');
  });
});

function Harness({ initial = '' }: { initial?: string }) {
  const [code, setCode] = useState(initial);
  return (
    <>
      <CodeEditor ariaLabel="Python code" value={code} onChange={setCode} />
      <output data-testid="value">{code}</output>
    </>
  );
}

describe('CodeEditor', () => {
  it('edits code, indents with Tab and shows line numbers', () => {
    render(<Harness initial={'x = 1\nreturn x'} />);
    const editor = screen.getByLabelText('Python code') as HTMLTextAreaElement;
    expect(editor.value).toBe('x = 1\nreturn x');
    expect(screen.getByText(/^1\s+2$/)).toBeInTheDocument();
    editor.setSelectionRange(0, 0);
    fireEvent.keyDown(editor, { key: 'Tab' });
    expect(screen.getByTestId('value').textContent).toBe('    x = 1\nreturn x');
  });

  it('inserts picked or dropped data as Python, never as {{...}}', () => {
    render(<Harness initial="" />);
    const editor = screen.getByLabelText('Python code');
    fireEvent.focus(editor);
    act(() => useInsertTarget.getState().insert?.('{{nodes.http_1.output.body}}'));
    expect(screen.getByTestId('value').textContent).toBe('nodes["http_1"]["body"]');
    const data = { getData: (type: string) => (type === FIELD_DRAG_MIME ? '{{input.total}}' : '') };
    fireEvent.drop(editor, { dataTransfer: data });
    expect(screen.getByTestId('value').textContent).toContain('input["total"]');
  });
});

describe('Wait node', () => {
  it('shows when a paused run continues', () => {
    render(<WaitBanner wait={wait} label="Wait 10 minutes" />);
    expect(screen.getByTestId('wait-banner')).toHaveTextContent('Wait 10 minutes paused this run until');
    expect(screen.getByTestId('wait-banner')).toHaveTextContent('continues automatically');
  });

  it('checks the run again when a short wait is due', async () => {
    const soon = { ...wait, resume_at: new Date(Date.now() + 200).toISOString() };
    const get = vi.spyOn(api, 'getExecution')
      .mockResolvedValueOnce(execution('paused', soon))
      .mockResolvedValue(execution('completed', { ...soon, status: 'fired' }));
    vi.spyOn(api, 'listExecutions').mockResolvedValue([]);
    await useEditorStore.getState().openExecution('exe_1');
    expect(useEditorStore.getState().notice?.text).toMatch(/^Waiting until .* continues automatically/);
    await waitFor(() => expect(useEditorStore.getState().execution?.status).toBe('completed'), { timeout: 5000 });
    expect(get).toHaveBeenCalledTimes(2);
    expect(useEditorStore.getState().notice?.text).toBe('Execution completed.');
  });
});

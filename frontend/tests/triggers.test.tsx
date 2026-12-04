/* Click Trigger run button, Chat Trigger box and chat Run dialog. */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { RunDialog } from '@/components/editor/Dialogs';
import { ChatTriggerBox, ClickTriggerButton } from '@/components/editor/TriggerControls';
import { newExternalRuns, runPayloadHint, runPayloadTemplate } from '@/lib/runHelpers';
import { isRunActive, useEditorStore } from '@/store/editorStore';
import type { ExecutionDetail, ExecutionSummary } from '@/types/workflow';

const original = useEditorStore.getState();

afterEach(() => {
  useEditorStore.setState({ run: original.run, busy: null, execution: null });
});

function mockRun(result = true) {
  const run = vi.fn().mockResolvedValue(result);
  useEditorStore.setState({ run, busy: null, execution: null });
  return run;
}

describe('Click Trigger', () => {
  it('starts a run with the configured sample payload', () => {
    const run = mockRun();
    render(<ClickTriggerButton config={{ sample_payload: { name: 'Ada' } }} />);
    fireEvent.click(screen.getByTestId('click-trigger-run'));
    expect(run).toHaveBeenCalledWith({ name: 'Ada' });
  });

  it('is disabled while a run is starting or active, so a run cannot start twice', () => {
    mockRun();
    useEditorStore.setState({ execution: { id: 'exe_1', status: 'running' } as ExecutionDetail });
    render(<ClickTriggerButton config={{}} />);
    expect(screen.getByTestId('click-trigger-run')).toBeDisabled();
    expect(screen.getByTestId('click-trigger-run')).toHaveTextContent('Running');
    expect(isRunActive({ status: 'pending' })).toBe(true);
    expect(isRunActive({ status: 'completed' })).toBe(false);
  });
});

describe('Chat Trigger', () => {
  it('sends the typed message as {message} and clears the box after the run starts', async () => {
    const run = mockRun();
    render(<ChatTriggerBox config={{ placeholder: 'Ask me', sample_message: '' }} />);
    const box = screen.getByLabelText('Chat message');
    expect(box).toHaveAttribute('placeholder', 'Ask me');
    fireEvent.change(box, { target: { value: 'Summarize this text' } });
    fireEvent.click(screen.getByTestId('chat-trigger-send'));
    await waitFor(() => expect(run).toHaveBeenCalledWith({ message: 'Summarize this text' }));
    await waitFor(() => expect(box).toHaveValue(''));
    expect(screen.getByText(/Last sent: Summarize this text/)).toBeInTheDocument();
  });

  it('rejects an empty message without starting a run', () => {
    const run = mockRun();
    render(<ChatTriggerBox config={{}} />);
    fireEvent.change(screen.getByLabelText('Chat message'), { target: { value: '   ' } });
    fireEvent.click(screen.getByTestId('chat-trigger-send'));
    expect(run).not.toHaveBeenCalled();
    expect(screen.getByText('Enter a message before sending.')).toBeInTheDocument();
  });

  it('Enter sends, Shift+Enter does not; the message is kept when the run did not start', async () => {
    const run = mockRun(false);
    render(<ChatTriggerBox config={{ sample_message: 'hello' }} />);
    const box = screen.getByLabelText('Chat message');
    fireEvent.keyDown(box, { key: 'Enter', shiftKey: true });
    expect(run).not.toHaveBeenCalled();
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(run).toHaveBeenCalledWith({ message: 'hello' }));
    expect(box).toHaveValue('hello');
  });

  it('the Run dialog asks for a message for chat workflows', () => {
    const onRun = vi.fn();
    render(<RunDialog chat initial={runPayloadTemplate('core.chat_trigger', { sample_message: 'hi' })} hint={runPayloadHint('core.chat_trigger')} onRun={onRun} onClose={() => {}} />);
    expect(screen.getByLabelText('Chat message')).toHaveValue('hi');
    expect(screen.getByText(/\{\{trigger\.message\}\}/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Chat message'), { target: { value: '' } });
    fireEvent.click(screen.getByText('▶ Send and run'));
    expect(onRun).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText('Chat message'), { target: { value: 'go' } });
    fireEvent.click(screen.getByText('▶ Send and run'));
    expect(onRun).toHaveBeenCalledWith({ message: 'go' });
  });

  it('chat runs are treated as editor runs, not external runs', () => {
    const rows = [
      { id: 'a', trigger_type: 'chat', created_at: '2026-11-17T10:00:00Z' },
      { id: 'b', trigger_type: 'form', created_at: '2026-11-17T10:01:00Z' },
      { id: 'c', trigger_type: 'manual', created_at: '2026-11-17T10:02:00Z' },
    ] as ExecutionSummary[];
    expect(newExternalRuns(new Set(), rows).map((r) => r.id)).toEqual(['b']);
  });
});

describe('long-running nodes', () => {
  it('explains slow AI calls instead of looking frozen', async () => {
    const { slowNodeHint } = await import('@/components/CustomNode');
    expect(slowNodeHint('ai.generate', 5)).toBeNull();
    expect(slowNodeHint('ai.generate', 40)).toContain('retried automatically');
    expect(slowNodeHint('core.set', 20)).toBeNull();
    expect(slowNodeHint('core.set', 45)).toContain('Still running (45s)');
  });

  it('shows Running…, not Sending…, once the backend reports the execution', () => {
    mockRun();
    useEditorStore.setState({ busy: null, execution: { id: 'exe_1', status: 'running' } as ExecutionDetail });
    render(<ChatTriggerBox config={{}} />);
    expect(screen.getByTestId('chat-trigger-send')).toHaveTextContent('Running');
    expect(screen.getByTestId('chat-trigger-send')).toBeDisabled();
  });
});

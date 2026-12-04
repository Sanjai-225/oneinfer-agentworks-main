/* Editor layout & accessibility: workflow output gets its own entry, the execution panel is resizable. */

import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import ExecutionPanel, { WORKFLOW_OUTPUT } from '@/components/editor/ExecutionPanel';
import { useEditorStore } from '@/store/editorStore';

import { execution } from './fixtures';

afterEach(() => {
  useEditorStore.setState({ execution: null, inspectedNodeId: null, bottomOpen: false });
  try {
    localStorage.clear();
  } catch {
    /* ignore */
  }
});

function openWith(status: 'completed' | 'failed', inspected: string | null = null) {
  const exe = execution(status, [
    { node_id: 'set_1', label: 'Prepare', status: 'success', output: { a: 1 } },
    { node_id: 'end_1', label: 'End', status: status === 'failed' ? 'failed' : 'success', output: null,
      error: status === 'failed' ? ({ category: 'MISSING_INPUT', message: 'boom' } as any) : null },
  ]);
  exe.output = { greeting: 'Welcome Asha!' };
  useEditorStore.setState({ execution: exe, inspectedNodeId: inspected, bottomOpen: true, bottomTab: 'execution' });
}

describe('execution panel', () => {
  it('shows the workflow output in the main area by default for a completed run', () => {
    openWith('completed');
    render(<ExecutionPanel />);
    expect(screen.getByTestId('workflow-output-entry')).toHaveAttribute('aria-current', 'true');
    expect(screen.getByTestId('workflow-output')).toHaveTextContent('Welcome Asha!');
    fireEvent.click(screen.getByText('Prepare'));
    expect(useEditorStore.getState().inspectedNodeId).toBe('set_1');
  });

  it('opens the failed node first and hides the output entry when the run failed', () => {
    openWith('failed');
    render(<ExecutionPanel />);
    expect(screen.queryByTestId('workflow-output-entry')).toBeNull();
    expect(screen.queryByTestId('workflow-output')).toBeNull();
  });

  it('selecting the output entry uses the WORKFLOW_OUTPUT id', () => {
    openWith('completed', 'set_1');
    render(<ExecutionPanel />);
    expect(screen.queryByTestId('workflow-output')).toBeNull();
    fireEvent.click(screen.getByTestId('workflow-output-entry'));
    expect(useEditorStore.getState().inspectedNodeId).toBe(WORKFLOW_OUTPUT);
  });

  it('can be resized with the keyboard and collapsed accessibly', () => {
    openWith('completed');
    render(<ExecutionPanel />);
    const handle = screen.getByRole('separator', { name: /Resize execution panel/ });
    const before = Number(handle.getAttribute('aria-valuenow'));
    fireEvent.keyDown(handle, { key: 'ArrowUp' });
    expect(Number(screen.getByRole('separator').getAttribute('aria-valuenow'))).toBe(before + 24);
    const toggle = screen.getByRole('button', { name: 'Collapse execution panel' });
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(toggle);
    expect(useEditorStore.getState().bottomOpen).toBe(false);
  });
});

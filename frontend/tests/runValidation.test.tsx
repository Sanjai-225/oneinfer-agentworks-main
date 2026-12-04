/* Run validation: the workflow is re-validated for the current user before every run; problems block it. */

import { afterEach, describe, expect, it, vi } from 'vitest';

import { api } from '@/lib/api';
import { canonicalToFlow } from '@/lib/workflowMapping';
import { useEditorStore } from '@/store/editorStore';

import { demoDefinition } from './fixtures';

const original = useEditorStore.getState();

function setup() {
  const { nodes, edges } = canonicalToFlow(demoDefinition);
  useEditorStore.setState({ nodes, edges, workflowId: 'wf_1', dirty: false, busy: null, execution: null, validation: null });
}

afterEach(() => {
  useEditorStore.setState({ nodes: original.nodes, edges: original.edges, workflowId: null, dirty: false, validation: null, execution: null });
  vi.restoreAllMocks();
});

describe('run validation', () => {
  it('blocks the run and opens Problems with actionable messages when validation fails', async () => {
    setup();
    const missing = { category: 'MISSING_CREDENTIALS', severity: 'error', node_id: 'http', message: "Node 'ai_generate_1' has no Google Gemini API key configured.", suggestion: 'Add a key' };
    vi.spyOn(api, 'validate').mockResolvedValue({ valid: false, issues: [missing], order: [], trigger_node_id: null } as any);
    const run = vi.spyOn(api, 'run');
    expect(await useEditorStore.getState().run({})).toBe(false);
    expect(run).not.toHaveBeenCalled();
    const st = useEditorStore.getState();
    expect(st.bottomTab).toBe('problems');
    expect(st.validation?.issues[0].message).toContain('Google Gemini API key');
    expect(st.notice?.text).toContain('Fix 1 problem before running');
  });

  it('re-validates even when an earlier validation failed, so a fixed setup can run', async () => {
    setup();
    useEditorStore.setState({ validation: { valid: false, issues: [], order: [], trigger_node_id: null } as any });
    vi.spyOn(api, 'validate').mockResolvedValue({ valid: true, issues: [], order: [], trigger_node_id: 'trigger' } as any);
    expect(await useEditorStore.getState().prepareRun()).toBe(true);
    expect(useEditorStore.getState().validation?.valid).toBe(true);
  });
});

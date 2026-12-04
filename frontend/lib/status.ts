import type { ExecutionStatus, NodeRunStatus } from '@/types/workflow';

export const NODE_STATUS_STYLE: Record<NodeRunStatus, { color: string; label: string }> = {
  pending: { color: 'var(--st-pending)', label: 'Pending' },
  running: { color: 'var(--st-running)', label: 'Running' },
  success: { color: 'var(--success)', label: 'Success' },
  failed: { color: 'var(--danger)', label: 'Failed' },
  skipped: { color: 'var(--st-skipped)', label: 'Skipped' },
  waiting: { color: 'var(--warning)', label: 'Waiting' },
};

export const EXECUTION_STATUS_STYLE: Record<ExecutionStatus, { color: string; label: string }> = {
  pending: { color: 'var(--st-pending)', label: 'Pending' },
  running: { color: 'var(--st-running)', label: 'Running' },
  completed: { color: 'var(--success)', label: 'Completed' },
  failed: { color: 'var(--danger)', label: 'Failed' },
  paused: { color: 'var(--warning)', label: 'Paused' },
  cancelled: { color: 'var(--st-skipped)', label: 'Cancelled' },
};

/** Theme-aware category colours (CSS variables defined per theme in app/globals.css). */
export const CATEGORY_COLOR: Record<string, string> = {
  triggers: 'var(--cat-triggers)',
  logic_flow: 'var(--cat-logic-flow)',
  data_operations: 'var(--cat-data-operations)',
  ai: 'var(--cat-ai)',
  human_in_the_loop: 'var(--cat-human-in-the-loop)',
  tools_utilities: 'var(--cat-tools-utilities)',
  integrations: 'var(--cat-integrations)',
};

export const UNKNOWN_CATEGORY_COLOR = 'var(--cat-unknown)';

/** `color` at `percent`% opacity; works with CSS variables, unlike appending a hex alpha suffix. */
export function withAlpha(color: string, percent: number): string {
  return `color-mix(in srgb, ${color} ${percent}%, transparent)`;
}

/** The seven library categories in display order (mirrors the backend NodeCategory enum). Categories the
 * backend adds later are appended, never dropped. */
export const CATEGORY_ORDER = ['triggers', 'logic_flow', 'data_operations', 'ai', 'human_in_the_loop', 'tools_utilities', 'integrations'];

export function categoryColor(category: string | undefined): string {
  return (category && CATEGORY_COLOR[category]) || UNKNOWN_CATEGORY_COLOR;
}

export function categoryLabel(category: string): string {
  return CATEGORY_LABEL[category] || category.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

export function orderCategories(present: string[]): string[] {
  const known = CATEGORY_ORDER.filter((c) => present.includes(c));
  return [...known, ...present.filter((c) => !CATEGORY_ORDER.includes(c)).sort()];
}

export const CATEGORY_LABEL: Record<string, string> = {
  triggers: 'Triggers',
  logic_flow: 'Logic & Flow',
  data_operations: 'Data Operations',
  ai: 'AI',
  human_in_the_loop: 'Human-in-the-Loop',
  tools_utilities: 'Tools & Utilities',
  integrations: 'Integrations',
};

export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return '—';
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(ms < 10000 ? 2 : 1)} s`;
}

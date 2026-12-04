'use client';

import { useEffect, useState } from 'react';
import { AlertTriangle, ArrowUpRight, Clock, LogOut, Plus, Trash2, Webhook, Workflow } from 'lucide-react';

import AppLink from '@/components/AppLink';
import { api } from '@/lib/api';
import { clearSession, getEmail } from '@/lib/auth';
import { isEmbedded, nav } from '@/lib/host';
import { EXECUTION_STATUS_STYLE, withAlpha } from '@/lib/status';
import type { ExecutionStatus, WorkflowSummary } from '@/types/workflow';

/** Semantic tone (a theme colour token) and pulse for the last-run badge (presentation only). */
const STATUS_TONE: Record<ExecutionStatus, { color: string; pulse: boolean }> = {
  completed: { color: 'var(--success)', pulse: false },
  failed: { color: 'var(--danger)', pulse: true },
  running: { color: 'var(--st-active)', pulse: true },
  pending: { color: 'var(--accent)', pulse: true },
  paused: { color: 'var(--warning)', pulse: false },
  cancelled: { color: 'var(--st-pending)', pulse: false },
};

function relativeTime(iso: string | null): string {
  if (!iso) return '—';
  const diff = Date.now() - new Date(iso).getTime();
  if (Number.isNaN(diff)) return '—';
  const s = Math.round(diff / 1000);
  if (s < 45) return 'just now';
  const m = Math.round(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.round(m / 60);
  if (h < 24) return `${h}h ago`;
  const d = Math.round(h / 24);
  if (d < 30) return `${d}d ago`;
  return new Date(iso).toLocaleDateString();
}

function StatusBadge({ status }: { status: ExecutionStatus }) {
  const tone = STATUS_TONE[status];
  const label = EXECUTION_STATUS_STYLE[status]?.label ?? status;
  return (
    <span
      className="status-pill"
      style={{ color: tone.color, background: withAlpha(tone.color, 10), border: `1px solid ${withAlpha(tone.color, 25)}` }}
      title={`Last run: ${label}`}
    >
      <span className="relative flex h-1.5 w-1.5">
        {tone.pulse && <span className="absolute inline-flex h-full w-full animate-ping rounded-full opacity-60" style={{ background: tone.color }} />}
        <span className="relative inline-flex h-1.5 w-1.5 rounded-full" style={{ background: tone.color }} />
      </span>
      {label}
    </span>
  );
}

function AppLogo() {
  return (
    <AppLink to="/workflows" className="group flex items-center gap-2.5">
      <span className="flex h-8 w-8 items-center justify-center rounded-md bg-indigo-500 transition-colors group-hover:bg-indigo-600">
        <Workflow size={16} className="text-white" strokeWidth={2.25} />
      </span>
      <span className="text-sm font-semibold tracking-tight text-[var(--text-primary)]">AgentWorks</span>
    </AppLink>
  );
}

/** The workflow list (AgentWorks home), shared by the AgentWorks site and the console element. */
export default function WorkflowList() {
  const [items, setItems] = useState<WorkflowSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const refresh = () => api.listWorkflows().then(setItems).catch((e) => setError(e.message));
  useEffect(() => {
    refresh();
  }, []);
  const email = getEmail() || '';
  const initial = (email[0] || '?').toUpperCase();
  // Inside the OneInfer console the console's own top bar names the page and the account.
  const embedded = isEmbedded();

  return (
    <div className="min-h-full">
      {!embedded && (
      <header className="sticky top-0 z-30 border-b border-tint/[0.06] bg-[var(--header-bg)] backdrop-blur-xl">
        <div className="mx-auto flex h-14 max-w-6xl items-center gap-3 px-4 sm:px-6">
          <AppLogo />
          <div className="ml-auto flex items-center gap-2">
            {email && (
              <span className="flex max-w-[200px] items-center gap-2 rounded-full border border-tint/[0.08] bg-tint/[0.03] py-1 pl-1 pr-3 sm:max-w-[260px]">
                <span className="flex h-6 w-6 flex-shrink-0 items-center justify-center rounded-full bg-indigo-500 text-[11px] font-semibold text-white">
                  {initial}
                </span>
                <span className="truncate text-xs text-[var(--text-secondary)]">{email}</span>
              </span>
            )}
            <button
              className="btn-icon"
              title="Sign out"
              aria-label="Sign out"
              onClick={() => {
                clearSession();
                nav().push('/login');
              }}
            >
              <LogOut size={16} />
            </button>
          </div>
        </div>
      </header>
      )}

      <main className={`mx-auto max-w-6xl px-4 pb-16 sm:px-6 ${embedded ? 'pt-6' : 'pt-10'}`}>
        {/* Hero */}
        <section className="mb-6 flex flex-col gap-4 sm:flex-row sm:items-end">
          <div className="min-w-0">
            <h1 className="text-2xl font-semibold tracking-tight text-[var(--text-primary)]">Workflows</h1>
            <p className="mt-1 text-sm text-[var(--text-secondary)]">Design, automate, and monitor autonomous agent pipelines</p>
          </div>
          <AppLink to="/workflows/new" className="btn-primary h-10 rounded-md px-4 text-sm sm:ml-auto">
            <Plus size={16} strokeWidth={2.5} />
            New workflow
          </AppLink>
        </section>

        {error && (
          <p className="mb-4 flex items-center gap-2 rounded-xl border border-rose-500/20 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
            <AlertTriangle size={14} />
            {error}
          </p>
        )}

        {items === null && !error && (
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {[0, 1, 2].map((i) => (
              <div key={i} className="h-[132px] animate-pulse rounded-xl border border-tint/[0.06] bg-tint/[0.025]" />
            ))}
            <p className="sr-only">Loading…</p>
          </div>
        )}

        {items?.length === 0 && (
          <div className="flex flex-col items-center rounded-lg border border-[var(--border)] bg-[var(--card-bg)] px-6 py-14 text-center">
            <span className="mb-4 flex h-12 w-12 items-center justify-center rounded-lg bg-[var(--accent-light)] text-indigo-300">
              <Workflow size={22} />
            </span>
            <p className="text-sm font-semibold text-[var(--text-primary)]">No workflows yet</p>
            <p className="mt-1 text-sm text-[var(--text-muted)]">
              <AppLink to="/workflows/new" className="font-medium text-indigo-300 underline-offset-2 hover:text-indigo-200 hover:underline">
                Create one
              </AppLink>{' '}
              manually or with the AI Designer.
            </p>
          </div>
        )}

        <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {items?.map((w, i) => (
            <li
              key={w.id}
              className="animate-fade-up group relative flex flex-col rounded-lg border border-[var(--border)] bg-[var(--card-bg)] p-5 transition-colors duration-150 hover:border-[var(--border-strong)] hover:bg-[var(--card-bg-hover)]"
              style={{ animationDelay: `${Math.min(i, 10) * 35}ms` }}
            >
              <div className="flex items-start gap-3">
                <span className="flex h-10 w-10 flex-shrink-0 items-center justify-center rounded-md bg-[var(--accent-light)] text-indigo-300">
                  <Workflow size={18} />
                </span>
                <AppLink to={`/workflows/${w.id}`} className="min-w-0 flex-1 after:absolute after:inset-0 after:rounded-lg after:content-['']">
                  <p className="truncate text-sm font-semibold tracking-tight text-[var(--text-primary)]">{w.name}</p>
                  <p className="mt-0.5 line-clamp-1 text-xs text-[var(--text-muted)]">{w.description || 'No description'}</p>
                </AppLink>
                <button
                  className="btn-icon relative z-10 -mr-1.5 -mt-1.5 opacity-70 hover:!bg-rose-500/10 hover:!text-rose-400 group-hover:opacity-100"
                  title="Delete workflow"
                  aria-label={`Delete ${w.name}`}
                  onClick={async () => {
                    if (!window.confirm(`Delete "${w.name}" and its execution history?`)) return;
                    await api.deleteWorkflow(w.id).catch((e) => setError(e.message));
                    refresh();
                  }}
                >
                  <Trash2 size={15} />
                </button>
              </div>

              <div className="mt-4 flex flex-wrap items-center gap-2">
                {w.last_execution_status && <StatusBadge status={w.last_execution_status} />}
                {w.active && (
                  <span className="status-pill border border-cyan-400/20 bg-cyan-500/10 text-cyan-300">
                    <span className="h-1.5 w-1.5 rounded-full bg-cyan-400" />
                    Active
                  </span>
                )}
                {w.has_webhook && (
                  <span className="status-pill border border-tint/[0.08] bg-tint/[0.04] text-[var(--text-secondary)]" title="webhook enabled">
                    <Webhook size={11} />
                    webhook enabled
                  </span>
                )}
              </div>

              <div className="mt-auto flex items-center gap-2 pt-4 text-[11px] text-[var(--text-muted)]">
                <span className="flex items-center gap-1" title={w.updated_at ? new Date(w.updated_at).toLocaleString() : undefined}>
                  <Clock size={12} />
                  updated {relativeTime(w.updated_at)}
                </span>
                <ArrowUpRight size={14} className="ml-auto text-[var(--text-muted)] opacity-0 transition-all group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-indigo-300 group-hover:opacity-100" />
              </div>
            </li>
          ))}
        </ul>
      </main>
    </div>
  );
}

'use client';

import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { AlertTriangle, ArrowUp, Check, CircleAlert, CircleDashed, Loader2, PanelLeftClose, RotateCcw, Sparkles, X } from 'lucide-react';

import { api } from '@/lib/api';
import type { WorkflowDefinition, WorkflowResponse } from '@/types/workflow';

interface ChatMessage {
  id: string;
  role: 'user' | 'assistant' | 'error';
  content?: string;
  workflow?: WorkflowResponse;
  /** The canvas before this design was applied (for Undo); null when the canvas was empty. */
  previous?: WorkflowDefinition | null;
  undone?: boolean;
}

interface ChatPanelProps {
  onWorkflowGenerated: (workflow: WorkflowDefinition) => void;
  onClose?: () => void;
  /** Collapse the dock that hosts the panel (presentation only). */
  onCollapse?: () => void;
  /** The workflow on the canvas right now (sent so a follow-up request updates it), or null when empty. */
  getCurrent?: () => WorkflowDefinition | null;
  /** Put a previous canvas back (Undo). */
  onRestore?: (definition: WorkflowDefinition | null) => void;
}

export type RequirementState = 'covered' | 'partial' | 'missing' | 'unclear' | 'planned';

export interface DesignerReply {
  title: string;
  mode: 'new' | 'update';
  summary: string;
  requirements: { id: string; text: string; state: RequirementState }[];
  defaults: { name: string; value: string }[];
  steps: string[];
  status: { kind: 'ready' | 'setup' | 'problems'; items: string[] };
  limitations: string[];
  /** Set when the requirements were not double-checked by the reviewer (it was unavailable). */
  reviewNote: string | null;
}

const COVERAGE_STATE: Record<string, RequirementState> = {
  covered: 'covered',
  partially_covered: 'partial',
  missing: 'missing',
  unclear: 'unclear',
};

function shortValue(value: unknown): string {
  const text = typeof value === 'string' ? value : JSON.stringify(value);
  return text.length > 40 ? `${text.slice(0, 37)}…` : text;
}

/**
 * What the AI Designer tells the user about a design: what it covers (the reviewer's verdict per requirement when
 * available, otherwise the designer's plan), the defaults to adjust, the steps, and whether it can run now.
 * Readiness is never claimed unless the backend says the workflow is executable.
 */
export function designerReply(wf: WorkflowResponse): DesignerReply {
  const design = wf.design;
  const reviewed = (wf.requirement_coverage || []).filter((c) => c.description || c.requirement_id);
  const requirements = reviewed.length
    ? reviewed.map((c) => ({ id: c.requirement_id, text: c.description || c.requirement_id, state: COVERAGE_STATE[c.status] ?? 'unclear' }))
    : (design?.requirements || []).map((r) => ({ id: r.id, text: r.text, state: 'planned' as RequirementState }));

  const readiness = wf.execution_readiness;
  const errors = (readiness?.issues || []).filter((i) => i.severity === 'error');
  const setup = readiness?.needs_setup ?? errors.filter((i) => i.category === 'MISSING_CREDENTIALS');
  const design_problems = errors.filter((i) => !setup.some((s) => s.message === i.message));
  const status: DesignerReply['status'] =
    readiness?.executable
      ? { kind: 'ready', items: [] }
      : design_problems.length
        ? { kind: 'problems', items: design_problems.slice(0, 4).map((i) => i.message) }
        : { kind: 'setup', items: setup.slice(0, 4).map((i) => (i.suggestion ? `${i.message} ${i.suggestion}` : i.message)) };

  return {
    title: wf.workflow_name,
    mode: wf.mode === 'update' ? 'update' : 'new',
    summary: design?.goal || wf.description || '',
    requirements,
    defaults: (design?.settings || []).slice(0, 6).map((s) => ({ name: s.name, value: shortValue(s.value) })),
    steps: wf.nodes.map((n) => n.label),
    status,
    limitations: design?.limitations || [],
    reviewNote:
      wf.review_available === false
        ? 'Not double-checked against your request this time: the reviewer model was busy. The workflow itself was validated.'
        : null,
  };
}

const STATE_ICON: Record<RequirementState, { Icon: typeof Check; color: string; label: string }> = {
  covered: { Icon: Check, color: 'var(--success)', label: 'covered' },
  planned: { Icon: Check, color: 'var(--accent)', label: 'planned' },
  partial: { Icon: CircleDashed, color: 'var(--warning)', label: 'partly covered' },
  unclear: { Icon: CircleDashed, color: 'var(--text-muted)', label: 'unclear' },
  missing: { Icon: X, color: 'var(--danger)', label: 'missing' },
};

function ReplyCard({ message, onUndo }: { message: ChatMessage; onUndo?: () => void }) {
  const reply = designerReply(message.workflow!);
  const statusColor = reply.status.kind === 'ready' ? 'var(--success)' : reply.status.kind === 'setup' ? 'var(--warning)' : 'var(--danger)';
  const StatusIcon = reply.status.kind === 'ready' ? Check : reply.status.kind === 'setup' ? AlertTriangle : CircleAlert;
  return (
    <div className="animate-fade-up overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface-strong)]" data-testid="designer-reply">
      <div className="space-y-1 px-3.5 pt-3">
        <div className="flex items-center gap-2">
          <p className="min-w-0 flex-1 truncate text-[13px] font-semibold text-[var(--text-primary)]">{reply.title}</p>
          <span className="rounded-full px-1.5 py-0.5 text-[9.5px] font-semibold uppercase tracking-wide text-[var(--accent)]" style={{ background: 'var(--accent-light)' }}>
            {reply.mode === 'update' ? 'Updated' : 'New'}
          </span>
        </div>
        {reply.summary && <p className="text-[12px] leading-relaxed text-[var(--text-secondary)]">{reply.summary}</p>}
      </div>

      {reply.requirements.length > 0 && (
        <section className="px-3.5 pt-3" aria-label="Requirements">
          <p className="mb-1 text-[10px] font-semibold uppercase tracking-[0.08em] text-[var(--text-muted)]">Your requirements</p>
          <ul className="space-y-1">
            {reply.requirements.map((r) => {
              const s = STATE_ICON[r.state];
              return (
                <li key={r.id + r.text} className="flex gap-2 text-[12px] leading-snug text-[var(--text-primary)]" title={s.label}>
                  <s.Icon size={13} className="mt-0.5 flex-shrink-0" style={{ color: s.color }} aria-label={s.label} />
                  <span className="min-w-0 flex-1">{r.text}</span>
                </li>
              );
            })}
          </ul>
        </section>
      )}

      {reply.defaults.length > 0 && (
        <section className="px-3.5 pt-3" aria-label="Defaults">
          <p className="mb-1 text-[10px] font-semibold uppercase tracking-[0.08em] text-[var(--text-muted)]">Defaults you can change</p>
          <div className="flex flex-wrap gap-1">
            {reply.defaults.map((d) => (
              <span key={d.name} className="rounded-md border border-[var(--border)] px-1.5 py-0.5 font-mono text-[10.5px] text-[var(--text-secondary)]">
                {d.name}: <span className="text-[var(--text-primary)]">{d.value}</span>
              </span>
            ))}
          </div>
        </section>
      )}

      {reply.steps.length > 0 && (
        <p className="px-3.5 pt-3 text-[11px] leading-relaxed text-[var(--text-muted)]">
          <span className="font-semibold uppercase tracking-[0.08em]">Steps </span>
          {reply.steps.join(' → ')}
        </p>
      )}

      {reply.limitations.length > 0 && (
        <p className="px-3.5 pt-2 text-[11px] leading-relaxed text-[var(--text-muted)]">Not included yet: {reply.limitations.join(' ')}</p>
      )}
      {reply.reviewNote && (
        <p className="px-3.5 pt-2 text-[11px] leading-relaxed text-[var(--text-muted)]" data-testid="review-note">
          {reply.reviewNote}
        </p>
      )}

      <div className="mt-3 flex items-start gap-2 border-t border-[var(--border)] px-3.5 py-2.5" style={{ color: statusColor }}>
        <StatusIcon size={13} className="mt-0.5 flex-shrink-0" />
        <div className="min-w-0 flex-1 text-[11.5px] leading-snug">
          <p className="font-semibold">{reply.status.kind === 'ready' ? 'Ready to run' : reply.status.kind === 'setup' ? 'Needs setup before it can run' : 'Needs changes before it can run'}</p>
          {reply.status.items.map((t) => (
            <p key={t} className="text-[var(--text-secondary)]">{t}</p>
          ))}
        </div>
        {onUndo &&
          (message.undone ? (
            <span className="flex-shrink-0 text-[11px] text-[var(--text-muted)]">Undone</span>
          ) : (
            <button type="button" onClick={onUndo} className="btn-icon h-6 w-auto flex-shrink-0 gap-1 px-1.5 text-[11px]" title="Put the canvas back as it was">
              <RotateCcw size={12} /> Undo
            </button>
          ))}
      </div>
    </div>
  );
}

const PHASES = ['Understanding your request…', 'Designing the workflow…', 'Checking it against your request…'];

/** Something worth updating: at least two nodes (a lone starting trigger is still an empty workflow). */
export function isWorkflow(def: WorkflowDefinition | null): boolean {
  return !!def && def.nodes.length > 1;
}

export default function ChatPanel({ onWorkflowGenerated, onClose, onCollapse, getCurrent, onRestore }: ChatPanelProps) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [phase, setPhase] = useState(0);
  // A lone node (e.g. the Click trigger a new workflow starts with) is not a workflow to update yet.
  const [hasCanvas, setHasCanvas] = useState(() => isWorkflow(getCurrent?.() ?? null));
  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  // Scroll only the message list (scrollIntoView would also scroll the panel and hide its header).
  const scrollToBottom = useCallback(() => {
    const list = listRef.current;
    if (list) list.scrollTo?.({ top: list.scrollHeight, behavior: 'smooth' });
  }, []);
  useEffect(() => {
    scrollToBottom();
  }, [messages, isLoading, scrollToBottom]);
  useEffect(() => {
    if (!isLoading) {
      setPhase(0);
      return undefined;
    }
    const t1 = setTimeout(() => setPhase(1), 4000);
    const t2 = setTimeout(() => setPhase(2), 15000);
    return () => {
      clearTimeout(t1);
      clearTimeout(t2);
    };
  }, [isLoading]);
  // Grow the text box with its content (up to six lines).
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 132)}px`;
  }, [input]);

  const handleSubmit = async () => {
    const prompt = input.trim();
    if (!prompt || isLoading) return;
    const history = messages.filter((m) => m.role === 'user').map((m) => m.content || '');
    const previous = getCurrent?.() ?? null; // exactly what is on the canvas (for Undo)
    setMessages((prev) => [...prev, { id: `u-${Date.now()}`, role: 'user', content: prompt }]);
    setInput('');
    setIsLoading(true);
    try {
      const workflow = await api.generate(prompt, { history, currentWorkflow: isWorkflow(previous) ? previous : null });
      onWorkflowGenerated(workflow);
      setHasCanvas(true);
      setMessages((prev) => [...prev, { id: `a-${Date.now()}`, role: 'assistant', workflow, previous }]);
    } catch (error: any) {
      setMessages((prev) => [...prev, { id: `e-${Date.now()}`, role: 'error', content: error?.message || 'The AI Designer could not answer.' }]);
    } finally {
      setIsLoading(false);
      inputRef.current?.focus();
    }
  };

  const undo = (id: string) => {
    const message = messages.find((m) => m.id === id);
    if (!message || !onRestore) return;
    onRestore(message.previous ?? null);
    setHasCanvas(isWorkflow(message.previous ?? null));
    setMessages((prev) => prev.map((m) => (m.id === id ? { ...m, undone: true } : m)));
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      void handleSubmit();
    }
  };

  return (
    <div className="relative flex h-full min-h-0 flex-col">
      <div className="relative flex flex-shrink-0 items-center justify-between gap-2 border-b border-[var(--border)] px-4 py-3">
        <h2 className="flex items-center gap-2 text-[13px] font-semibold tracking-tight text-[var(--text-primary)]">
          <Sparkles size={15} className="text-[var(--accent)]" />
          AI Designer
        </h2>
        <div className="flex flex-shrink-0 gap-0.5">
          {onCollapse && (
            <button className="btn-icon h-7 w-7" onClick={onCollapse} title="Collapse panel" aria-label="Collapse panel">
              <PanelLeftClose size={15} />
            </button>
          )}
          {onClose && (
            <button className="btn-icon h-7 w-7" onClick={onClose} aria-label="Close designer" title="Close designer">
              <X size={15} />
            </button>
          )}
        </div>
      </div>

      <div ref={listRef} className="relative min-h-0 flex-1 space-y-3 overflow-y-auto px-4 py-4" aria-live="polite">
        {messages.length === 0 && !isLoading && (
          <div className="flex h-full flex-col items-center justify-center px-2 text-center" data-testid="designer-empty">
            <span className="mb-3 flex h-10 w-10 items-center justify-center rounded-xl text-[var(--accent)]" style={{ background: 'var(--accent-light)' }}>
              <Sparkles size={18} />
            </span>
            <p className="text-[13px] font-semibold text-[var(--text-primary)]">What do you want to automate?</p>
            <p className="mt-1 max-w-[16rem] text-[12px] leading-relaxed text-[var(--text-muted)]">
              Describe the goal in your own words. You get a workflow with sensible defaults you can change, checked against your request.
            </p>
          </div>
        )}
        {messages.map((msg) =>
          msg.role === 'user' ? (
            <div key={msg.id} className="flex justify-end">
              <p className="animate-fade-up max-w-[88%] whitespace-pre-wrap break-words rounded-2xl rounded-br-md px-3 py-2 text-[12.5px] leading-relaxed text-white" style={{ background: 'var(--accent)' }}>
                {msg.content}
              </p>
            </div>
          ) : msg.role === 'error' ? (
            <p key={msg.id} className="animate-fade-up flex gap-2 rounded-xl px-3 py-2 text-[12px] leading-relaxed" style={{ background: 'var(--error-light)', color: 'var(--danger)' }} role="alert">
              <AlertTriangle size={14} className="mt-0.5 flex-shrink-0" />
              <span className="min-w-0 flex-1">{msg.content}</span>
            </p>
          ) : (
            <ReplyCard key={msg.id} message={msg} onUndo={onRestore ? () => undo(msg.id) : undefined} />
          ),
        )}
        {isLoading && (
          <p className="flex items-center gap-2 text-[12px] text-[var(--text-muted)]" data-testid="designer-working">
            <Loader2 size={13} className="animate-spin text-[var(--accent)]" />
            {PHASES[phase]}
          </p>
        )}
      </div>

      <div className="relative flex-shrink-0 border-t border-[var(--border)] p-3">
        <div className="flex items-end gap-2 rounded-xl border border-[var(--border)] bg-[var(--field-bg)] py-1.5 pl-3 pr-1.5 transition-colors focus-within:border-[var(--accent)] focus-within:shadow-[0_0_0_3px_var(--accent-light)]">
          <textarea
            ref={inputRef}
            aria-label="Describe your workflow"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder={hasCanvas ? 'Describe a change, or a new workflow…' : 'Describe what you want to automate…'}
            disabled={isLoading}
            rows={1}
            className="block max-h-[132px] min-h-[24px] flex-1 resize-none bg-transparent py-1 text-[13px] leading-relaxed text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none"
          />
          <button
            onClick={() => void handleSubmit()}
            disabled={!input.trim() || isLoading}
            className="btn-primary h-8 w-8 flex-shrink-0 rounded-lg p-0"
            aria-label="Send"
            title="Send (Enter)"
          >
            {isLoading ? <Loader2 size={14} className="animate-spin" /> : <ArrowUp size={15} strokeWidth={2.5} />}
          </button>
        </div>
      </div>
    </div>
  );
}

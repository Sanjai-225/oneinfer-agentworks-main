'use client';

/* In-node run controls for the Click Trigger and the Chat Trigger. Both start a real backend execution
 * through the store's `run` (which saves first, validates, and refuses duplicate starts); status and
 * results come only from backend polling. */

import { useState } from 'react';
import { Loader2, Play, SendHorizontal } from 'lucide-react';

import { runPayloadTemplate } from '@/lib/runHelpers';
import { isRunActive, useEditorStore } from '@/store/editorStore';

/** True while a run is starting or an execution is still pending/running. */
export function useRunLocked(): boolean {
  return useEditorStore((s) => !!s.busy || isRunActive(s.execution));
}

/** Stops React Flow from treating clicks/typing inside the control as canvas drags or shortcuts. */
const NO_CANVAS = 'nodrag nopan nowheel';

export function ClickTriggerButton({ config }: { config: Record<string, any> }) {
  const run = useEditorStore((s) => s.run);
  const starting = useEditorStore((s) => s.busy === 'starting');
  const locked = useRunLocked();
  return (
    <button
      type="button"
      className={`${NO_CANVAS} btn-run w-full justify-center py-1.5 text-xs`}
      disabled={locked}
      onClick={(e) => {
        e.stopPropagation();
        void run(runPayloadTemplate('core.manual_trigger', config));
      }}
      data-testid="click-trigger-run"
      title="Start the workflow with the default run payload"
    >
      {starting ? <Loader2 size={13} className="animate-spin" /> : <Play size={12} fill="currentColor" />}
      {starting ? 'Starting…' : locked ? 'Running…' : 'Run workflow'}
    </button>
  );
}

export function ChatTriggerBox({ config, compact = false }: { config: Record<string, any>; compact?: boolean }) {
  const run = useEditorStore((s) => s.run);
  const starting = useEditorStore((s) => s.busy === 'starting');
  const locked = useRunLocked();
  const [message, setMessage] = useState<string>(typeof config.sample_message === 'string' ? config.sample_message : '');
  const [error, setError] = useState<string | null>(null);
  const [lastSent, setLastSent] = useState<string | null>(null);

  const send = async () => {
    if (locked) return;
    if (!message.trim()) {
      setError('Enter a message before sending.');
      return;
    }
    setError(null);
    const sent = message;
    const started = await run({ message: sent });
    if (started) {
      setLastSent(sent);
      setMessage('');
    }
  };

  return (
    <div className={`${NO_CANVAS} space-y-1.5`} onClick={(e) => e.stopPropagation()} data-testid="chat-trigger-box">
      <textarea
        aria-label="Chat message"
        className="field resize-none text-xs"
        rows={compact ? 2 : 4}
        placeholder={config.placeholder || 'Type a message…'}
        value={message}
        onChange={(e) => {
          setMessage(e.target.value);
          if (error) setError(null);
        }}
        onKeyDown={(e) => {
          // Enter sends, Shift+Enter adds a line (like a chat box).
          if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            void send();
          }
        }}
      />
      {error && <p className="text-[10px] text-[var(--danger)]">{error}</p>}
      <div className="flex items-center gap-2">
        {lastSent && !compact && (
          <p className="min-w-0 flex-1 truncate text-[10px] text-[var(--text-muted)]" title={lastSent}>
            Last sent: {lastSent}
          </p>
        )}
        <button type="button" className="btn-run ml-auto py-1.5 text-xs" disabled={locked} onClick={() => void send()} data-testid="chat-trigger-send">
          {starting ? <Loader2 size={13} className="animate-spin" /> : <SendHorizontal size={13} />}
          {starting ? 'Sending…' : locked ? 'Running…' : 'Send'}
        </button>
      </div>
    </div>
  );
}

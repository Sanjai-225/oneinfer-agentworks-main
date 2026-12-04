'use client';

/* Config field widgets rendered from registry ui_fields. Expression-capable inputs register
 * themselves as the insertion target for the data picker ({{nodes.<id>.output...}}). */

import { useEffect, useRef, useState } from 'react';
import { create } from 'zustand';

import { cellText, previewReference, referencesIn } from '@/lib/dataView';
import { getAppRoot } from '@/lib/host';
import { useEditorStore } from '@/store/editorStore';

export const OPERATORS: { value: string; label: string; unary?: boolean }[] = [
  { value: 'eq', label: 'equals' },
  { value: 'neq', label: 'not equals' },
  { value: 'gt', label: '>' },
  { value: 'gte', label: '≥' },
  { value: 'lt', label: '<' },
  { value: 'lte', label: '≤' },
  { value: 'contains', label: 'contains' },
  { value: 'not_contains', label: 'does not contain' },
  { value: 'starts_with', label: 'starts with' },
  { value: 'ends_with', label: 'ends with' },
  { value: 'is_empty', label: 'is empty', unary: true },
  { value: 'not_empty', label: 'is not empty', unary: true },
  { value: 'is_true', label: 'is true', unary: true },
  { value: 'is_false', label: 'is false', unary: true },
  { value: 'regex', label: 'matches regex' },
];

/* ---------- insertion target for the data picker ---------- */
interface InsertTarget {
  insert: ((text: string) => void) | null;
  setInsert: (fn: ((text: string) => void) | null) => void;
}
export const useInsertTarget = create<InsertTarget>((set) => ({ insert: null, setInsert: (fn) => set({ insert: fn }) }));

/* ---------- drag & drop of data references (n8n-style) ---------- */
export const FIELD_DRAG_MIME = 'application/x-agentic-flow-expr';

/** Start dragging a data reference. `text/plain` lets the browser drop it into any input/textarea natively. */
export function startFieldDrag(e: React.DragEvent, expr: string) {
  e.dataTransfer.setData('text/plain', expr);
  e.dataTransfer.setData(FIELD_DRAG_MIME, expr);
  e.dataTransfer.effectAllowed = 'copy';
  getAppRoot()?.classList.add('af-dragging-field');
}

export function endFieldDrag() {
  getAppRoot()?.classList.remove('af-dragging-field');
}

/**
 * Drop handler for a text input/textarea. Browsers insert dropped `text/plain` at the drop point and fire an
 * input event (handled by onChange). Afterwards `apply` receives the element's final text; if the browser did
 * not insert anything (some engines, tests), the reference is inserted at the caret / end as a fallback.
 */
export function referenceDropHandler(getEl: () => HTMLInputElement | HTMLTextAreaElement | null,
                                     apply: (next: string) => void) {
  return (e: React.DragEvent<HTMLInputElement | HTMLTextAreaElement>) => {
    const expr = e.dataTransfer?.getData(FIELD_DRAG_MIME);
    if (!expr) return; // not one of our field chips: leave normal drop behaviour alone
    getAppRoot()?.classList.remove('af-dragging-field');
    const el = getEl();
    const before = el?.value ?? '';
    const caret = el?.selectionEnd ?? before.length;
    setTimeout(() => {
      const after = getEl()?.value ?? before;
      if (after !== before) apply(after);
      else apply(before.slice(0, caret) + expr + before.slice(caret));
      getEl()?.focus();
    }, 0);
  };
}

/** Values typed by users are strings; turn obvious numbers/booleans back into JSON scalars. */
export function parseScalar(text: string): unknown {
  const t = text.trim();
  if (t === '') return '';
  if (t.includes('{{')) return text;
  if (t === 'true') return true;
  if (t === 'false') return false;
  if (t === 'null') return null;
  if (/^-?\d+(\.\d+)?$/.test(t)) return Number(t);
  return text;
}

export function scalarToText(value: unknown): string {
  if (value === undefined || value === null) return '';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

/* ---------- JSON templates: JSON that may contain {{references}} ----------
 * The backend keeps the native type of any value that is *exactly one* {{reference}}
 * (number stays number, object stays object). So the canonical storage is plain JSON whose
 * typed references are whole strings: {"amount": "{{nodes.set_1.output.amount}}"}.
 * For readability the editor shows/accepts such references *unquoted*:
 *   {"amount": {{nodes.set_1.output.amount}}, "note": "Total {{nodes.set_1.output.amount}}"}
 * Quoted text with other characters around a reference stays a string (interpolation). */

const WHOLE_REF = /^\s*\{\{[^{}]*\}\}\s*$/;

/** Quote every {{...}} token that appears outside a JSON string literal. */
export function quoteBareReferences(text: string): string {
  let out = '';
  let inString = false;
  let i = 0;
  while (i < text.length) {
    const ch = text[i];
    if (inString) {
      out += ch;
      if (ch === '\\') {
        out += text[i + 1] ?? '';
        i += 2;
        continue;
      }
      if (ch === '"') inString = false;
      i += 1;
      continue;
    }
    if (ch === '"') {
      inString = true;
      out += ch;
      i += 1;
      continue;
    }
    if (ch === '{' && text[i + 1] === '{') {
      const close = text.indexOf('}}', i + 2);
      if (close !== -1) {
        out += JSON.stringify(text.slice(i, close + 2));
        i = close + 2;
        continue;
      }
    }
    out += ch;
    i += 1;
  }
  return out;
}

export type TemplateParse = { ok: true; value: unknown } | { ok: false; error: string };

/**
 * Parse editor text into a typed config value.
 * - empty -> null
 * - JSON (objects, arrays, numbers, booleans, null, quoted strings), with bare {{refs}} allowed
 * - anything else is plain text (embedded {{refs}} are interpolated as text by the backend)
 * Text that starts like an object/array but is not valid JSON is an error (never silently a string).
 */
export function parseJsonTemplate(text: string): TemplateParse {
  const trimmed = text.trim();
  if (!trimmed) return { ok: true, value: null };
  try {
    return { ok: true, value: JSON.parse(quoteBareReferences(trimmed)) };
  } catch (e: any) {
    if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
      return { ok: false, error: `Invalid JSON: ${e?.message || 'syntax error'}` };
    }
    return { ok: true, value: text };
  }
}

const sameValue = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** Render a stored value for editing; parseJsonTemplate(formatJsonTemplate(v)) round-trips to v. */
export function formatJsonTemplate(value: unknown, pretty = true): string {
  if (value === undefined || value === null) return '';
  if (typeof value === 'string') {
    if (WHOLE_REF.test(value)) return value.trim();
    const reparsed = parseJsonTemplate(value);
    // Incomplete JSON being typed (parse error) and plain text show as-is; text that would
    // re-parse as another type (e.g. "42", "true") is shown quoted so it stays a string.
    if (!reparsed.ok || sameValue(reparsed.value, value)) return value;
    return JSON.stringify(value);
  }
  const json = pretty ? JSON.stringify(value, null, 2) : JSON.stringify(value);
  // Show whole-reference strings unquoted ("{{x}}" -> {{x}}) to signal that they keep their type.
  return json.replace(/"(\{\{[^{}"\\]*\}\})"/g, '$1');
}

/** Parser for single-line JSON-capable inputs: falls back to the raw text while JSON is incomplete. */
export function parseTemplateValue(text: string): unknown {
  const parsed = parseJsonTemplate(text);
  if (!parsed.ok) return text;
  return parsed.value === null && !text.trim() ? '' : parsed.value;
}

export function ExpressionInput({
  value,
  onChange,
  placeholder,
  multiline,
  ariaLabel,
  parse = false,
  parser,
  formatter,
}: {
  value: unknown;
  onChange: (v: unknown) => void;
  placeholder?: string | null;
  multiline?: boolean;
  ariaLabel?: string;
  parse?: boolean;
  /** Custom text -> value parser (overrides `parse`). */
  parser?: (text: string) => unknown;
  /** Custom value -> text formatter. */
  formatter?: (value: unknown) => string;
}) {
  const ref = useRef<HTMLInputElement & HTMLTextAreaElement>(null);
  const setInsert = useInsertTarget((s) => s.setInsert);
  const text = formatter ? formatter(value) : scalarToText(value);
  const emit = (t: string) => onChange(parser ? parser(t) : parse ? parseScalar(t) : t);
  const onFocus = () =>
    setInsert((snippet: string) => {
      const el = ref.current;
      const current = el?.value ?? text;
      const start = el?.selectionStart ?? current.length;
      const end = el?.selectionEnd ?? current.length;
      emit(current.slice(0, start) + snippet + current.slice(end));
    });
  const hasExpr = text.includes('{{');
  const common = {
    ref,
    value: text,
    placeholder: placeholder || undefined,
    'aria-label': ariaLabel,
    onFocus,
    onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => emit(e.target.value),
    onDrop: referenceDropHandler(() => ref.current, emit),
    className: `field-mono ${hasExpr ? 'text-[var(--accent-hover)]' : ''}`,
  };
  return (
    <>
      {multiline ? <textarea rows={3} {...common} /> : <input {...common} />}
      {hasExpr && <ReferenceStrip text={text} />}
    </>
  );
}

/**
 * Mapped values, shown under a field: one chip per {{...}} reference, with its value from the latest run
 * (or "not run yet"). Display only; the backend resolves references when the workflow runs.
 */
export function ReferenceStrip({ text }: { text: string }) {
  const execution = useEditorStore((s) => s.execution);
  const triggerNodeId = useEditorStore((s) => s.nodes.find((n) => s.registryByOp[n.data.node.operation || '']?.is_trigger)?.id ?? null);
  const refs = referencesIn(text);
  if (!refs.length) return null;
  const outputs: Record<string, unknown> = {};
  execution?.nodes.forEach((n) => {
    if (n.status === 'success') outputs[n.node_id] = n.output;
  });
  return (
    <div className="mt-1 flex flex-wrap gap-1" data-testid="reference-strip">
      {refs.slice(0, 8).map((raw, i) => {
        const p = previewReference(raw, outputs, triggerNodeId);
        const text =
          p.state === 'value' ? cellText(p.value, 60) : p.state === 'not_run' ? 'not run yet' : p.state === 'missing' ? 'missing in last run' : 'resolved at run time';
        return (
          <span
            key={`${raw}-${i}`}
            title={raw}
            className="inline-flex max-w-full items-center gap-1 truncate rounded-md px-1.5 py-0.5 font-mono text-[10px]"
            style={{
              background: 'color-mix(in srgb, var(--accent) 12%, transparent)',
              color: p.state === 'missing' ? 'var(--warning)' : 'var(--accent-hover)',
            }}
          >
            <b className="font-semibold">{p.label}</b>
            <span className="truncate text-[var(--text-muted)]">= {text}</span>
          </span>
        );
      })}
    </div>
  );
}

export function JsonEditor({ value, onChange, ariaLabel }: { value: unknown; onChange: (v: unknown) => void; ariaLabel?: string }) {
  const [text, setText] = useState(() => (value === undefined ? '' : JSON.stringify(value, null, 2)));
  const [error, setError] = useState<string | null>(null);
  const last = useRef(value);
  useEffect(() => {
    if (JSON.stringify(value) !== JSON.stringify(last.current)) {
      setText(value === undefined ? '' : JSON.stringify(value, null, 2));
      last.current = value;
    }
  }, [value]);
  const commit = () => {
    if (!text.trim()) {
      setError(null);
      last.current = null;
      onChange(null);
      return;
    }
    try {
      const parsed = JSON.parse(text);
      setError(null);
      last.current = parsed;
      onChange(parsed);
    } catch (e: any) {
      setError(`Invalid JSON: ${e.message}`);
    }
  };
  return (
    <div>
      <textarea aria-label={ariaLabel} rows={5} className="field-mono" value={text} onChange={(e) => setText(e.target.value)} onBlur={commit} />
      {error && <p className="mt-1 text-[10px] text-[var(--danger)]">{error}</p>}
    </div>
  );
}

/**
 * Multi-line JSON-with-references editor (End output, HTTP body). Commits on blur; invalid
 * object/array JSON is reported and never saved as a string.
 */
export function JsonTemplateEditor({
  value,
  onChange,
  ariaLabel,
  placeholder,
}: {
  value: unknown;
  onChange: (v: unknown) => void;
  ariaLabel?: string;
  placeholder?: string | null;
}) {
  const ref = useRef<HTMLTextAreaElement>(null);
  const setInsert = useInsertTarget((s) => s.setInsert);
  const [text, setText] = useState(() => formatJsonTemplate(value));
  const [error, setError] = useState<string | null>(null);
  const last = useRef(value);
  useEffect(() => {
    if (!sameValue(value, last.current)) {
      setText(formatJsonTemplate(value));
      last.current = value;
    }
  }, [value]);
  const commit = (next: string) => {
    const parsed = parseJsonTemplate(next);
    if (!parsed.ok) {
      setError(parsed.error);
      return;
    }
    setError(null);
    last.current = parsed.value;
    onChange(parsed.value);
  };
  const onFocus = () =>
    setInsert((snippet: string) => {
      const el = ref.current;
      const current = el?.value ?? text;
      const start = el?.selectionStart ?? current.length;
      const end = el?.selectionEnd ?? current.length;
      const next = current.slice(0, start) + snippet + current.slice(end);
      setText(next);
      commit(next);
    });
  return (
    <div>
      <textarea
        ref={ref}
        aria-label={ariaLabel}
        rows={5}
        className={`field-mono ${text.includes('{{') ? 'text-[var(--accent-hover)]' : ''}`}
        placeholder={placeholder || '{"total": {{nodes.set_1.output.amount}}, "note": "Hi {{trigger.name}}"}'}
        value={text}
        onFocus={onFocus}
        onChange={(e) => setText(e.target.value)}
        onBlur={() => commit(text)}
        onDrop={referenceDropHandler(() => ref.current, (next) => {
          setText(next);
          commit(next);
        })}
      />
      {error && <p className="mt-1 text-[10px] text-[var(--danger)]">{error}</p>}
    </div>
  );
}

export function KeyValueEditor({
  value,
  onChange,
  jsonValues = false,
}: {
  value: Record<string, unknown> | undefined;
  onChange: (v: Record<string, unknown>) => void;
  /** Parse values as JSON templates (objects, arrays, numbers, typed references). */
  jsonValues?: boolean;
}) {
  const entries = Object.entries(value || {});
  const update = (rows: [string, unknown][]) => onChange(Object.fromEntries(rows.filter(([k]) => k !== '' || rows.length === 1)));
  return (
    <div className="space-y-1.5">
      {entries.map(([k, v], idx) => (
        <div key={idx} className="flex gap-1.5">
          <input
            aria-label="key"
            className="field-mono w-2/5"
            value={k}
            onChange={(e) => update(entries.map((row, i) => (i === idx ? [e.target.value, row[1]] : row)))}
          />
          <div className="flex-1">
            <ExpressionInput
              ariaLabel="value"
              parse
              parser={jsonValues ? parseTemplateValue : undefined}
              formatter={jsonValues ? (val) => formatJsonTemplate(val, false) : undefined}
              value={v}
              onChange={(nv) => update(entries.map((row, i) => (i === idx ? [row[0], nv] : row)))}
            />
          </div>
          <button className="btn-ghost px-2" aria-label="remove" onClick={() => update(entries.filter((_, i) => i !== idx))}>
            ✕
          </button>
        </div>
      ))}
      <button className="btn-ghost" onClick={() => onChange({ ...(value || {}), [`key${entries.length + 1}`]: '' })}>
        + Add
      </button>
    </div>
  );
}

interface Rule {
  left: unknown;
  operator: string;
  right?: unknown;
}
interface Conditions {
  combinator: 'all' | 'any';
  rules: Rule[];
}

export function ConditionsEditor({ value, onChange }: { value: Conditions | undefined; onChange: (v: Conditions) => void }) {
  const cond: Conditions = value && Array.isArray(value.rules) ? value : { combinator: 'all', rules: [] };
  const setRule = (idx: number, patch: Partial<Rule>) =>
    onChange({ ...cond, rules: cond.rules.map((r, i) => (i === idx ? { ...r, ...patch } : r)) });
  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2 text-[11px] text-[var(--text-secondary)]">
        Match
        <select aria-label="combinator" className="field w-auto" value={cond.combinator} onChange={(e) => onChange({ ...cond, combinator: e.target.value as 'all' | 'any' })}>
          <option value="all">all rules</option>
          <option value="any">any rule</option>
        </select>
      </div>
      {cond.rules.map((rule, idx) => {
        const unary = OPERATORS.find((o) => o.value === rule.operator)?.unary;
        return (
          <div key={idx} className="space-y-1.5 rounded-lg p-2" style={{ background: 'var(--surface-sunken)' }}>
            <ExpressionInput ariaLabel={`rule ${idx + 1} left`} parse value={rule.left} placeholder="{{nodes.set_1.output.amount}}" onChange={(v) => setRule(idx, { left: v })} />
            <div className="flex gap-1.5">
              <select aria-label={`rule ${idx + 1} operator`} className="field w-1/2" value={rule.operator} onChange={(e) => setRule(idx, { operator: e.target.value })}>
                {OPERATORS.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
              {!unary && (
                <div className="flex-1">
                  <ExpressionInput ariaLabel={`rule ${idx + 1} right`} parse value={rule.right} placeholder="value" onChange={(v) => setRule(idx, { right: v })} />
                </div>
              )}
              <button className="btn-ghost px-2" aria-label="remove rule" disabled={cond.rules.length <= 1} onClick={() => onChange({ ...cond, rules: cond.rules.filter((_, i) => i !== idx) })}>
                ✕
              </button>
            </div>
          </div>
        );
      })}
      <button className="btn-ghost" onClick={() => onChange({ ...cond, rules: [...cond.rules, { left: '', operator: 'eq', right: '' }] })}>
        + Add rule
      </button>
    </div>
  );
}

interface SetField {
  name: string;
  value: unknown;
  type: string;
}

export function SetFieldsEditor({ value, onChange }: { value: SetField[] | undefined; onChange: (v: SetField[]) => void }) {
  const fields = Array.isArray(value) ? value : [];
  const setField = (idx: number, patch: Partial<SetField>) => onChange(fields.map((f, i) => (i === idx ? { ...f, ...patch } : f)));
  return (
    <div className="space-y-2">
      {fields.map((f, idx) => (
        <div key={idx} className="space-y-1.5 rounded-lg p-2" style={{ background: 'var(--surface-sunken)' }}>
          <div className="flex gap-1.5">
            <input aria-label={`field ${idx + 1} name`} className="field-mono flex-1" placeholder="name (a.b.c)" value={f.name} onChange={(e) => setField(idx, { name: e.target.value })} />
            <select aria-label={`field ${idx + 1} type`} className="field w-24" value={f.type || 'auto'} onChange={(e) => setField(idx, { type: e.target.value })}>
              {['auto', 'string', 'number', 'boolean', 'object', 'array'].map((t) => (
                <option key={t}>{t}</option>
              ))}
            </select>
            <button className="btn-ghost px-2" aria-label="remove field" onClick={() => onChange(fields.filter((_, i) => i !== idx))}>
              ✕
            </button>
          </div>
          <ExpressionInput ariaLabel={`field ${idx + 1} value`} parse value={f.value} placeholder="value or {{trigger.field}}" onChange={(v) => setField(idx, { value: v })} />
        </div>
      ))}
      <button className="btn-ghost" onClick={() => onChange([...fields, { name: '', value: '', type: 'auto' }])}>
        + Add field
      </button>
    </div>
  );
}

/* ---------- dot-path helpers for config keys like "auth.type" ---------- */
export function getPath(obj: Record<string, any>, path: string): any {
  return path.split('.').reduce((acc: any, k) => (acc == null ? undefined : acc[k]), obj);
}

export function setPath(obj: Record<string, any>, path: string, value: unknown): Record<string, any> {
  const [head, ...rest] = path.split('.');
  const clone = { ...(obj || {}) };
  clone[head] = rest.length ? setPath(clone[head] || {}, rest.join('.'), value) : value;
  return clone;
}

/* ---------- Code node editor ---------- */

/** Turn a data reference into the Python that reads the same value inside a Code node:
 *  {{nodes.set_1.output.items[0].id}} -> nodes["set_1"]["items"][0]["id"], {{input.x}} -> input["x"].
 *  Anything that is not a single plain reference is returned unchanged. */
export function referenceToPython(snippet: string): string {
  const m = /^\s*\{\{\s*([^{}|]+?)\s*\}\}\s*$/.exec(snippet);
  if (!m) return snippet;
  const segments: (string | number)[] = [];
  const re = /\[(\d+)\]|\[\s*"([^"]*)"\s*\]|\[\s*'([^']*)'\s*\]|\.?([^.[\]]+)/g;
  let part: RegExpExecArray | null;
  while ((part = re.exec(m[1])) !== null) {
    if (part[1] !== undefined) segments.push(Number(part[1]));
    else segments.push(part[2] ?? part[3] ?? part[4]);
  }
  const [root, ...rest] = segments;
  if (typeof root !== 'string' || !['nodes', 'input', 'trigger', 'item', 'loop', 'execution'].includes(root)) return snippet;
  // {{nodes.<id>.output...}}: inside the Code node, nodes['<id>'] already is that node's output.
  if (root === 'nodes' && rest.length >= 2 && rest[1] === 'output') rest.splice(1, 1);
  return root + rest.map((s) => (typeof s === 'number' ? `[${s}]` : `[${JSON.stringify(s)}]`)).join('');
}

/** Monospace Python editor. Tab indents (4 spaces); the data picker inserts Python accessors, not {{...}}. */
export function CodeEditor({ value, onChange, ariaLabel }: { value: unknown; onChange: (v: string) => void; ariaLabel?: string }) {
  const ref = useRef<HTMLTextAreaElement>(null);
  const setInsert = useInsertTarget((s) => s.setInsert);
  const text = typeof value === 'string' ? value : '';
  const lines = text.split('\n').length;
  const replaceSelection = (snippet: string) => {
    const el = ref.current;
    const start = el?.selectionStart ?? text.length;
    const end = el?.selectionEnd ?? text.length;
    onChange(text.slice(0, start) + snippet + text.slice(end));
    requestAnimationFrame(() => {
      if (el) el.selectionStart = el.selectionEnd = start + snippet.length;
    });
  };
  return (
    <div className="flex overflow-hidden rounded-md border border-[var(--border)]" style={{ background: 'var(--surface-sunken)' }}>
      <pre aria-hidden className="select-none px-2 py-2 text-right font-mono text-[11px] leading-[18px] text-[var(--text-muted)]">
        {Array.from({ length: lines }, (_, i) => i + 1).join('\n')}
      </pre>
      <textarea
        ref={ref}
        aria-label={ariaLabel}
        data-testid="code-editor"
        spellCheck={false}
        autoCapitalize="off"
        autoCorrect="off"
        wrap="off"
        rows={Math.min(Math.max(lines + 1, 10), 28)}
        className="min-w-0 flex-1 resize-y bg-transparent px-2 py-2 font-mono text-[12px] leading-[18px] text-[var(--text-primary)] outline-none"
        value={text}
        onFocus={() => setInsert((snippet: string) => replaceSelection(referenceToPython(snippet)))}
        onChange={(e) => onChange(e.target.value)}
        onDrop={(e) => {
          const dropped = e.dataTransfer.getData(FIELD_DRAG_MIME) || e.dataTransfer.getData('text/plain');
          if (!dropped) return;
          e.preventDefault();
          replaceSelection(referenceToPython(dropped));
        }}
        onKeyDown={(e) => {
          if (e.key === 'Tab' && !e.shiftKey && !e.ctrlKey && !e.metaKey) {
            e.preventDefault();
            replaceSelection('    ');
          }
        }}
      />
    </div>
  );
}

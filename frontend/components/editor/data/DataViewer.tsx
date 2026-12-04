'use client';

/* Node data inspector with three views (n8n-style): JSON tree, Table and Schema.
 *
 * With `nodeId`, every key at any depth (including array elements) is draggable: dropping it on a
 * configuration field inserts `{{nodes.<id>.output.<path>}}`, which the backend resolves at run time.
 * With `expected`, the value is a skeleton built from inferred fields (no real data yet): values are
 * hidden and the views say so. Nothing here fabricates data. */

import { useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, GripVertical } from 'lucide-react';

import { endFieldDrag, startFieldDrag, useInsertTarget } from '@/components/editor/fields';
import { cellText, displayPath, nodeExpression, schemaOf, tableOf, typeOf, type DataType, type PathPart } from '@/lib/dataView';

export type DataView = 'json' | 'table' | 'schema';

const TYPE_COLOR: Record<DataType, string> = {
  string: 'var(--success)',
  number: 'var(--accent)',
  boolean: 'var(--warning)',
  null: 'var(--text-muted)',
  object: 'var(--text-secondary)',
  array: 'var(--text-secondary)',
};

interface Props {
  value: unknown;
  /** Makes fields draggable as references into this node's output. */
  nodeId?: string;
  /** The value is a skeleton of expected fields (the node has not produced real data yet). */
  expected?: boolean;
  initialView?: DataView;
  /** Tree levels expanded initially. */
  expandDepth?: number;
}

export function DataViewer({ value, nodeId, expected = false, initialView = 'json', expandDepth = 2 }: Props) {
  const [view, setView] = useState<DataView>(initialView);
  return (
    <div className="text-[11px]" data-testid="data-viewer">
      <div className="flex items-center gap-0.5 border-b border-[var(--border)] px-1.5 py-1" role="tablist" aria-label="Data view">
        {(['json', 'table', 'schema'] as DataView[]).map((v) => (
          <button
            key={v}
            role="tab"
            aria-selected={view === v}
            className={`rounded px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${view === v ? 'bg-[var(--surface-hover)] text-[var(--text-primary)]' : 'text-[var(--text-muted)] hover:text-[var(--text-secondary)]'}`}
            onClick={() => setView(v)}
          >
            {v}
          </button>
        ))}
        {expected && <span className="ml-auto text-[10px] italic text-[var(--text-muted)]">expected fields · not run yet</span>}
      </div>
      <div className="p-1.5">
        {view === 'json' && <JsonTree value={value} nodeId={nodeId} expected={expected} expandDepth={expandDepth} />}
        {view === 'table' && (expected ? <p className="p-2 text-[var(--text-muted)]">Run the workflow to see values in a table.</p> : <DataTable value={value} />)}
        {view === 'schema' && <SchemaView value={value} nodeId={nodeId} expected={expected} />}
      </div>
    </div>
  );
}

/* ---------------------------------------------------------------- draggable key */
function FieldKey({ label, parts, nodeId }: { label: string; parts: PathPart[]; nodeId?: string }) {
  const insert = useInsertTarget((s) => s.insert);
  const expr = nodeId ? nodeExpression(nodeId, parts) : null;
  if (!expr) return <span className="text-[var(--text-primary)]">{label}</span>;
  return (
    <span
      draggable
      role="button"
      tabIndex={0}
      title={`Drag into a field (or click to insert): ${expr}`}
      className="inline-flex cursor-grab items-center gap-0.5 rounded px-0.5 font-medium text-[var(--accent)] hover:bg-[var(--surface-hover)] active:cursor-grabbing"
      data-testid={`drag-${expr}`}
      onDragStart={(e) => startFieldDrag(e, expr)}
      onDragEnd={endFieldDrag}
      onClick={(e) => {
        e.stopPropagation();
        if (insert) insert(expr);
        else void navigator.clipboard?.writeText(expr);
      }}
      onKeyDown={(e) => {
        if (e.key === 'Enter' && insert) insert(expr);
      }}
    >
      <GripVertical size={10} className="opacity-50" />
      {label}
    </span>
  );
}

/* ---------------------------------------------------------------- JSON tree */
function JsonTree({ value, nodeId, expected, expandDepth }: { value: unknown; nodeId?: string; expected: boolean; expandDepth: number }) {
  if (value === undefined) return <p className="p-2 text-[var(--text-muted)]">No data.</p>;
  const t = typeOf(value);
  if (t !== 'object' && t !== 'array') {
    return (
      <div className="flex items-center gap-2 px-1 py-0.5 font-mono">
        <FieldKey label="(output)" parts={[]} nodeId={nodeId} />
        <Scalar value={value} expected={expected} />
      </div>
    );
  }
  return (
    <div className="font-mono" role="tree">
      {nodeId && (
        <div className="px-1 pb-0.5">
          <FieldKey label="(entire output)" parts={[]} nodeId={nodeId} />
        </div>
      )}
      <Children value={value} parts={[]} depth={0} nodeId={nodeId} expected={expected} expandDepth={expandDepth} />
    </div>
  );
}

const MAX_CHILDREN = 100;

function Children({ value, parts, depth, nodeId, expected, expandDepth }: { value: unknown; parts: PathPart[]; depth: number; nodeId?: string; expected: boolean; expandDepth: number }) {
  const entries: [PathPart, unknown][] = Array.isArray(value)
    ? value.map((v, i) => [i, v] as [PathPart, unknown])
    : Object.entries(value as Record<string, unknown>);
  return (
    <ul className="space-y-px" style={{ paddingLeft: depth ? 12 : 0 }}>
      {entries.slice(0, MAX_CHILDREN).map(([key, child]) => (
        <TreeRow key={String(key)} k={key} value={child} parts={[...parts, key]} depth={depth} nodeId={nodeId} expected={expected} expandDepth={expandDepth} />
      ))}
      {entries.length > MAX_CHILDREN && <li className="px-1 text-[var(--text-muted)]">… {entries.length - MAX_CHILDREN} more</li>}
    </ul>
  );
}

function TreeRow({ k, value, parts, depth, nodeId, expected, expandDepth }: { k: PathPart; value: unknown; parts: PathPart[]; depth: number; nodeId?: string; expected: boolean; expandDepth: number }) {
  const t = typeOf(value);
  const branch = t === 'object' || t === 'array';
  const [open, setOpen] = useState(depth < expandDepth);
  const size = branch ? (t === 'array' ? (value as unknown[]).length : Object.keys(value as object).length) : 0;
  return (
    <li role="treeitem" aria-selected={false} aria-expanded={branch ? open : undefined}>
      <div className="flex items-center gap-1 rounded px-1 py-0.5 hover:bg-[var(--surface-hover)]">
        {branch ? (
          <button type="button" className="text-[var(--text-muted)]" onClick={() => setOpen(!open)} aria-label={open ? 'Collapse' : 'Expand'}>
            {open ? <ChevronDown size={11} /> : <ChevronRight size={11} />}
          </button>
        ) : (
          <span className="w-[11px]" />
        )}
        <FieldKey label={typeof k === 'number' ? `[${k}]` : k} parts={parts} nodeId={nodeId} />
        {branch ? (
          <span className="text-[var(--text-muted)]">{t === 'array' ? `array(${size})` : `{${size}}`}</span>
        ) : (
          <Scalar value={value} expected={expected} />
        )}
      </div>
      {branch && open && <Children value={value} parts={parts} depth={depth + 1} nodeId={nodeId} expected={expected} expandDepth={expandDepth} />}
    </li>
  );
}

function Scalar({ value, expected }: { value: unknown; expected: boolean }) {
  if (expected) return <span className="italic text-[var(--text-muted)]">expected</span>;
  const t = typeOf(value);
  const text = t === 'string' ? JSON.stringify(value) : String(value ?? 'null');
  return (
    <span className="min-w-0 truncate" style={{ color: TYPE_COLOR[t] }} title={text}>
      {text.length > 200 ? `${text.slice(0, 199)}…` : text}
    </span>
  );
}

/* ---------------------------------------------------------------- table */
function DataTable({ value }: { value: unknown }) {
  const model = useMemo(() => tableOf(value), [value]);
  if (!model.rows.length) return <p className="p-2 text-[var(--text-muted)]">Empty — nothing to show.</p>;
  return (
    <div className="max-h-80 overflow-auto">
      <table className="w-full border-collapse font-mono text-[10.5px]" data-testid="data-table">
        <thead className="sticky top-0" style={{ background: 'var(--surface)' }}>
          <tr>
            {model.columns.map((c) => (
              <th key={c} className="border-b border-[var(--border)] px-1.5 py-1 text-left font-semibold text-[var(--text-secondary)]">
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {model.rows.map((row, i) => (
            <tr key={i} className="hover:bg-[var(--surface-hover)]">
              {model.columns.map((c) => (
                <td key={c} className="max-w-[240px] truncate border-b border-[var(--border)] px-1.5 py-0.5" style={{ color: TYPE_COLOR[typeOf(row[c])] }} title={cellText(row[c], 2000)}>
                  {cellText(row[c])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/* ---------------------------------------------------------------- schema */
function SchemaView({ value, nodeId, expected }: { value: unknown; nodeId?: string; expected: boolean }) {
  const rows = useMemo(() => schemaOf(value), [value]);
  if (!rows.length) {
    return <p className="p-2 text-[var(--text-muted)]">{typeOf(value) === 'object' || typeOf(value) === 'array' ? 'No fields.' : `A single ${typeOf(value)} value.`}</p>;
  }
  return (
    <ul className="space-y-px font-mono" data-testid="data-schema">
      {rows.map((r) => (
        <li key={r.path} className="flex items-center gap-2 rounded px-1 py-0.5 hover:bg-[var(--surface-hover)]" style={{ paddingLeft: 4 + Math.max(0, r.depth) * 10 }}>
          <FieldKey label={r.path} parts={r.parts} nodeId={nodeId} />
          <span className="ml-auto flex gap-1">
            {(expected ? ['?'] : r.types).map((t) => (
              <span key={t} className="rounded px-1 text-[9.5px]" style={{ color: TYPE_COLOR[t as DataType] || 'var(--text-muted)', border: '1px solid var(--border)' }}>
                {t}
              </span>
            ))}
          </span>
        </li>
      ))}
    </ul>
  );
}

export { displayPath };

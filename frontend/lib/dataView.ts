/* Pure helpers for inspecting node data: path segments that the backend expression parser accepts,
 * expression building, schema (path → type) and table derivation. No React here (unit-tested). */

export type PathPart = string | number;

export type DataType = 'string' | 'number' | 'boolean' | 'object' | 'array' | 'null';

export function typeOf(value: unknown): DataType {
  if (value === null || value === undefined) return 'null';
  if (Array.isArray(value)) return 'array';
  if (typeof value === 'object') return 'object';
  if (typeof value === 'number') return 'number';
  if (typeof value === 'boolean') return 'boolean';
  return 'string';
}

/**
 * One path segment in the syntax of `backend/app/engine/expressions.py::parse_path`:
 * `.name` for plain keys, `[0]` for array indexes, `["odd key"]` otherwise. Returns null when the key
 * cannot be expressed (it contains `]` or `}}`, or both kinds of quotes).
 */
export function pathSegment(part: PathPart): string | null {
  if (typeof part === 'number') return `[${part}]`;
  if (/^[A-Za-z0-9_\-$]+$/.test(part)) return `.${part}`;
  if (part.includes(']') || part.includes('}}')) return null;
  if (!part.includes('"')) return `["${part}"]`;
  if (!part.includes("'")) return `['${part}']`;
  return null;
}

/** `.a.b[0]["x y"]`, or null when some segment cannot be expressed. */
export function pathString(parts: PathPart[]): string | null {
  let out = '';
  for (const p of parts) {
    const seg = pathSegment(p);
    if (seg === null) return null;
    out += seg;
  }
  return out;
}

/**
 * The expression that references `parts` inside a node's output. The trigger's output is also
 * reachable as `{{trigger...}}`, but `nodes.<id>.output` works for every node, so it is always used.
 */
export function nodeExpression(nodeId: string, parts: PathPart[]): string | null {
  const path = pathString(parts);
  return path === null ? null : `{{nodes.${nodeId}.output${path}}}`;
}

/** Human-readable path for display: `user.email`, `items[0].id`, `(output)` for the root. */
export function displayPath(parts: PathPart[]): string {
  if (!parts.length) return '(output)';
  return parts.map((p, i) => (typeof p === 'number' ? `[${p}]` : i === 0 ? p : `.${p}`)).join('');
}

export interface SchemaRow {
  /** `items[].id` style path (array elements merged). */
  path: string;
  /** Concrete path of the first occurrence, used to build a draggable expression. */
  parts: PathPart[];
  types: DataType[];
  depth: number;
}

/**
 * Structure of `value`: one row per distinct path with every type seen there. Array elements are merged
 * (`items[]`), so a list of 1,000 objects yields one row per field.
 */
export function schemaOf(value: unknown, maxRows = 400): SchemaRow[] {
  const rows = new Map<string, SchemaRow>();
  const visit = (v: unknown, label: string, parts: PathPart[], depth: number) => {
    if (rows.size >= maxRows) return;
    const t = typeOf(v);
    if (label) {
      const row = rows.get(label);
      if (row) {
        if (!row.types.includes(t)) row.types.push(t);
      } else {
        rows.set(label, { path: label, parts, types: [t], depth });
      }
    }
    if (t === 'array') {
      (v as unknown[]).slice(0, 200).forEach((item, i) => visit(item, `${label}[]`, [...parts, i], depth + 1));
    } else if (t === 'object') {
      Object.entries(v as Record<string, unknown>).forEach(([k, child]) =>
        visit(child, label ? `${label}.${k}` : k, [...parts, k], depth + 1),
      );
    }
  };
  visit(value, '', [], -1);
  return Array.from(rows.values());
}

export interface TableModel {
  columns: string[];
  rows: Record<string, unknown>[];
  /** `records`: an array of objects (one row per item); `keyvalue`: one row per key of an object;
   *  `values`: an array of scalars; `scalar`: a single value. */
  kind: 'records' | 'keyvalue' | 'values' | 'scalar';
}

/** Table representation: arrays of objects become rows × columns (union of keys, first-seen order). */
export function tableOf(value: unknown, maxRows = 500): TableModel {
  if (Array.isArray(value)) {
    const items = value.slice(0, maxRows);
    if (items.length && items.every((i) => typeOf(i) === 'object')) {
      const columns: string[] = [];
      items.forEach((i) => Object.keys(i as object).forEach((k) => columns.includes(k) || columns.push(k)));
      return { kind: 'records', columns, rows: items as Record<string, unknown>[] };
    }
    return { kind: 'values', columns: ['#', 'value'], rows: items.map((v, i) => ({ '#': i, value: v })) };
  }
  if (typeOf(value) === 'object') {
    const entries = Object.entries(value as Record<string, unknown>);
    // An object whose single key holds an array of records (e.g. {items: [...]}) reads best as that table.
    if (entries.length === 1 && Array.isArray(entries[0][1])) return tableOf(entries[0][1], maxRows);
    return { kind: 'keyvalue', columns: ['key', 'value'], rows: entries.map(([key, v]) => ({ key, value: v })) };
  }
  return { kind: 'scalar', columns: ['value'], rows: [{ value }] };
}

/** Compact one-line rendering of a cell value. */
export function cellText(value: unknown, max = 120): string {
  if (value === undefined) return '';
  if (value === null) return 'null';
  const text = typeof value === 'object' ? JSON.stringify(value) : String(value);
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

/** Inferred field paths (`.a.b[0]`) from the backend → path parts, so "expected" fields render as a tree. */
export function partsFromPath(path: string): PathPart[] {
  const parts: PathPart[] = [];
  const re = /\.([A-Za-z0-9_\-$]+)|\[(-?\d+)\]|\[(["'])(.*?)\3\]/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(path))) {
    if (m[1] !== undefined) parts.push(m[1]);
    else if (m[2] !== undefined) parts.push(Number(m[2]));
    else parts.push(m[4]);
  }
  return parts;
}

/** Build a skeleton object (values are `null`) from inferred field paths, for the "expected fields" tree. */
export function skeletonFromPaths(paths: string[]): unknown {
  let root: any = undefined;
  for (const path of paths) {
    const parts = partsFromPath(path);
    if (!parts.length) continue;
    if (root === undefined) root = typeof parts[0] === 'number' ? [] : {};
    let cur = root;
    parts.forEach((p, i) => {
      const last = i === parts.length - 1;
      const next = parts[i + 1];
      if (last) {
        if (cur[p as any] === undefined) cur[p as any] = null;
      } else {
        if (cur[p as any] === undefined || cur[p as any] === null) cur[p as any] = typeof next === 'number' ? [] : {};
        cur = cur[p as any];
      }
    });
  }
  return root ?? {};
}

/* ---------------------------------------------------------------- reference previews */

export interface ReferencePreview {
  /** The full `{{...}}` text. */
  raw: string;
  /** Short label, e.g. `set_1 › user.email`. */
  label: string;
  state: 'value' | 'not_run' | 'missing' | 'dynamic';
  value?: unknown;
}

const REF_RE = /\{\{(.*?)\}\}/g;

/** Every `{{...}}` reference in `text`, in order. */
export function referencesIn(text: string): string[] {
  return Array.from(text.matchAll(REF_RE), (m) => m[0]);
}

function walk(value: unknown, parts: PathPart[]): { found: boolean; value?: unknown } {
  let cur: any = value;
  for (const p of parts) {
    if (cur === null || cur === undefined || typeof cur !== 'object') return { found: false };
    if (Array.isArray(cur) && typeof p === 'number') {
      const idx = p < 0 ? cur.length + p : p;
      if (idx < 0 || idx >= cur.length) return { found: false };
      cur = cur[idx];
    } else if (Array.isArray(cur) && /^\d+$/.test(String(p))) {
      cur = cur[Number(p)];
    } else {
      if (!(String(p) in cur)) return { found: false };
      cur = cur[String(p)];
    }
  }
  return { found: true, value: cur };
}

/**
 * Preview of one reference against the latest execution's node outputs (display only; the backend
 * resolves references at run time). `nodeOutputs` maps node id → output for nodes that succeeded.
 */
export function previewReference(raw: string, nodeOutputs: Record<string, unknown>, triggerNodeId: string | null): ReferencePreview {
  const inner = raw.slice(2, -2).split('|')[0].trim();
  const nodeMatch = /^nodes\.([A-Za-z0-9_\-$]+)\.output(.*)$/.exec(inner);
  const triggerMatch = /^trigger(.*)$/.exec(inner);
  let nodeId: string | null = null;
  let rest = '';
  if (nodeMatch) [, nodeId, rest] = nodeMatch;
  else if (triggerMatch && triggerNodeId) [nodeId, rest] = [triggerNodeId, triggerMatch[1]];
  if (!nodeId) return { raw, label: inner, state: 'dynamic' };
  const parts = partsFromPath(rest);
  const label = `${nodeMatch ? nodeId : 'trigger'}${parts.length ? ' › ' + displayPath(parts) : ''}`;
  if (!(nodeId in nodeOutputs)) return { raw, label, state: 'not_run' };
  const hit = walk(nodeOutputs[nodeId], parts);
  return hit.found ? { raw, label, state: 'value', value: hit.value } : { raw, label, state: 'missing' };
}

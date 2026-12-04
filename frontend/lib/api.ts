/* Typed client for the Agentic Flow backend. All execution state shown in the UI comes from here. */

import { clearSession, getToken } from '@/lib/auth';
import type {
  AgentToolInfo,
  AIProviderInfo,
  ApprovalInfo,
  CredentialSummary,
  CredentialTestResult,
  CredentialTypeSpec,
  ExecutionDetail,
  ExecutionSummary,
  FormInfo,
  InferredOutputFields,
  LegacyNodeType,
  PublicForm,
  RegistryCatalogResponse,
  ValidationResult,
  WorkflowDefinition,
  WorkflowRecord,
  WorkflowResponse,
  WorkflowSummary,
} from '@/types/workflow';
import { SETTLED_STATUSES } from '@/types/workflow';

let apiBaseUrl =
  typeof process.env.NEXT_PUBLIC_API_URL === 'string' && process.env.NEXT_PUBLIC_API_URL
    ? process.env.NEXT_PUBLIC_API_URL.replace(/\/+$/, '')
    : '';
let unauthorizedHandler: (() => void) | null = null;

/**
 * Where the backend is and what a 401 means. The AgentWorks site keeps the defaults (same-origin /api proxy, go to
 * /login); inside the OneInfer console (widget/) the backend is AgentWorks' public URL and a 401 signs in again
 * with the console's session.
 */
export function configureApi(options: { baseUrl?: string; onUnauthorized?: (() => void) | null }): void {
  if (options.baseUrl !== undefined) apiBaseUrl = options.baseUrl.replace(/\/+$/, '');
  if (options.onUnauthorized !== undefined) unauthorizedHandler = options.onUnauthorized;
}

export class ApiError extends Error {
  status: number;
  detail: any;
  constructor(status: number, message: string, detail?: any) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

function messageFromDetail(detail: any, fallback: string): string {
  if (!detail) return fallback;
  if (typeof detail === 'string') return detail;
  if (typeof detail.message === 'string') {
    // Structured errors (e.g. AI designer failures) carry a concrete next step.
    return typeof detail.suggestion === 'string' && detail.suggestion ? `${detail.message} ${detail.suggestion}` : detail.message;
  }
  if (Array.isArray(detail)) {
    return detail.map((d: any) => `${(d.loc || []).slice(1).join('.')}: ${d.msg}`).join('; ');
  }
  return fallback;
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
  const token = getToken();
  if (token) headers.set('Authorization', `Bearer ${token}`);

  let res: Response;
  try {
    res = await fetch(`${apiBaseUrl}${path}`, { ...init, headers });
  } catch (err: any) {
    throw new ApiError(0, `Cannot reach the backend${apiBaseUrl ? ` at ${apiBaseUrl}` : ''}. Is it running? (${err?.message || 'network error'})`);
  }
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  let body: any = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = text;
  }
  if (!res.ok) {
    if (res.status === 401 && typeof window !== 'undefined' && !path.startsWith('/api/auth/')) {
      clearSession();
      if (unauthorizedHandler) unauthorizedHandler();
      else if (!window.location.pathname.startsWith('/login')) window.location.href = '/login';
    }
    const detail = body?.detail ?? body;
    throw new ApiError(res.status, messageFromDetail(detail, `Request failed (${res.status})`), detail);
  }
  return body as T;
}

const json = (data: unknown) => JSON.stringify(data);

export const api = {
  register: (email: string, password: string) =>
    request<{ access_token: string; user: { id: string; email: string } }>('/api/auth/register', {
      method: 'POST',
      body: json({ email, password }),
    }),
  login: (email: string, password: string) =>
    request<{ access_token: string; user: { id: string; email: string } }>('/api/auth/login', {
      method: 'POST',
      body: json({ email, password }),
    }),
  /** Sign in with the OneInfer console's session (AgentWorks inside the console, widget/). */
  /** issuer: which console (OneInfer API) the session is from, e.g. "enterprise" or "oneinfer". */
  oneinferLogin: (developerId: string, accessToken: string, issuer = 'enterprise') =>
    request<{ access_token: string; user: { id: string; email: string } }>('/api/auth/oneinfer', {
      method: 'POST',
      body: json({ developer_id: developerId, access_token: accessToken, issuer }),
    }),
  me: () => request<{ id: string; email: string }>('/api/auth/me'),

  registry: () => request<RegistryCatalogResponse>('/api/registry/nodes'),
  legacyNodeTypes: () => request<LegacyNodeType[]>('/api/registry/legacy'),
  /** AI Designer. `history`: earlier requests of the conversation; `currentWorkflow`: the canvas, to update it. */
  generate: (prompt: string, opts: { history?: string[]; currentWorkflow?: WorkflowDefinition | null } = {}) =>
    request<WorkflowResponse>('/api/workflows/generate', {
      method: 'POST',
      body: json({ prompt, history: opts.history ?? [], current_workflow: opts.currentWorkflow ?? null }),
    }),

  listWorkflows: () => request<WorkflowSummary[]>('/api/workflows'),
  getWorkflow: (id: string) => request<WorkflowRecord>(`/api/workflows/${id}`),
  createWorkflow: (definition: WorkflowDefinition) =>
    request<WorkflowRecord>('/api/workflows', { method: 'POST', body: json({ definition }) }),
  updateWorkflow: (id: string, definition: WorkflowDefinition) =>
    request<WorkflowRecord>(`/api/workflows/${id}`, { method: 'PUT', body: json({ definition }) }),
  deleteWorkflow: (id: string) => request<void>(`/api/workflows/${id}`, { method: 'DELETE' }),
  validate: (definition: WorkflowDefinition) =>
    request<ValidationResult>('/api/workflows/validate', { method: 'POST', body: json({ definition }) }),
  outputFields: (definition: WorkflowDefinition) =>
    request<{ nodes: Record<string, InferredOutputFields> }>('/api/workflows/output-fields', {
      method: 'POST',
      body: json({ definition }),
    }),
  run: (id: string, input: unknown) =>
    request<{ execution_id: string; status: string }>(`/api/workflows/${id}/run`, {
      method: 'POST',
      body: json({ input }),
    }),
  listExecutions: (id: string) => request<ExecutionSummary[]>(`/api/workflows/${id}/executions`),
  getExecution: (id: string) => request<ExecutionDetail>(`/api/executions/${id}`),
  cancelExecution: (id: string) => request<{ status: string }>(`/api/executions/${id}/cancel`, { method: 'POST' }),
  listApprovals: (status = 'pending') => request<ApprovalInfo[]>(`/api/approvals?status=${encodeURIComponent(status)}`),
  decideApproval: (id: string, decision: 'approve' | 'reject', comment?: string) =>
    request<ApprovalInfo>(`/api/approvals/${encodeURIComponent(id)}/${decision}`, {
      method: 'POST',
      body: json({ comment: comment?.trim() || null }),
    }),
  createWebhook: (id: string) =>
    request<{ token: string; url: string; method: string }>(`/api/workflows/${id}/webhook`, { method: 'POST' }),

  listCredentials: () => request<CredentialSummary[]>('/api/credentials'),
  createCredential: (type: string, name: string, data: Record<string, string>) =>
    request<CredentialSummary>('/api/credentials', { method: 'POST', body: json({ type, name, data }) }),
  deleteCredential: (id: string) => request<void>(`/api/credentials/${id}`, { method: 'DELETE' }),
  credentialTypeSpecs: () => request<CredentialTypeSpec[]>('/api/credentials/type-specs'),
  updateCredential: (id: string, patch: { name?: string; data?: Record<string, string> }) =>
    request<CredentialSummary>(`/api/credentials/${id}`, { method: 'PUT', body: json(patch) }),
  testCredential: (id: string) => request<CredentialTestResult>(`/api/credentials/${id}/test`, { method: 'POST' }),

  aiProviders: () => request<AIProviderInfo[]>('/api/ai/providers'),
  aiTools: () => request<AgentToolInfo[]>('/api/ai/tools'),

  setActive: (id: string, active: boolean) =>
    request<WorkflowSummary>(`/api/workflows/${id}/active`, { method: 'PATCH', body: json({ active }) }),
  listForms: (id: string) => request<FormInfo[]>(`/api/workflows/${id}/forms`),
  rotateForm: (id: string, nodeId: string) =>
    request<FormInfo>(`/api/workflows/${id}/forms/${encodeURIComponent(nodeId)}/rotate`, { method: 'POST' }),
};

/* ---------------- Public (unauthenticated) form API ----------------
 * Never attaches the editor's token and never redirects to /login: visitors are anonymous. */
export type PublicSubmitResult =
  | { ok: true; message: string }
  | { ok: false; status: number; message: string; errors: Record<string, string> };

export const publicForms = {
  async get(formId: string): Promise<PublicForm> {
    const res = await fetch(`${apiBaseUrl}/api/public/forms/${encodeURIComponent(formId)}`);
    const body = await res.json().catch(() => null);
    if (!res.ok) throw new ApiError(res.status, messageFromDetail(body?.detail, 'This form is not available.'), body?.detail);
    return body as PublicForm;
  },
  async submit(formId: string, data: Record<string, unknown>, honeypot: string): Promise<PublicSubmitResult> {
    let res: Response;
    try {
      res = await fetch(`${apiBaseUrl}/api/public/forms/${encodeURIComponent(formId)}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ data, _hp: honeypot }),
      });
    } catch {
      return { ok: false, status: 0, message: 'Could not reach the server. Check your connection and try again.', errors: {} };
    }
    const body = await res.json().catch(() => null);
    if (res.ok && body?.ok) return { ok: true, message: body.message };
    return {
      ok: false,
      status: res.status,
      message: body?.message || messageFromDetail(body?.detail, `Submission failed (${res.status}).`),
      errors: body?.errors || {},
    };
  },
};

/**
 * Poll an execution until it settles: a terminal status, or `paused` (waiting for a Human Approval;
 * polling restarts after the decision). Every update comes from the backend; nothing is simulated
 * client-side. Returns the settled detail, or null if aborted.
 */
export async function pollExecution(
  executionId: string,
  onUpdate: (detail: ExecutionDetail) => void,
  opts: { intervalMs?: number; signal?: AbortSignal; fetcher?: (id: string) => Promise<ExecutionDetail>; maxDurationMs?: number } = {},
): Promise<ExecutionDetail | null> {
  const interval = opts.intervalMs ?? 750;
  const fetcher = opts.fetcher ?? api.getExecution;
  // Polling is bounded: a stuck run never polls forever.
  const stopAt = Date.now() + (opts.maxDurationMs ?? 30 * 60 * 1000);
  for (;;) {
    if (opts.signal?.aborted || Date.now() > stopAt) return null;
    const detail = await fetcher(executionId);
    if (opts.signal?.aborted) return null;
    onUpdate(detail);
    if (SETTLED_STATUSES.includes(detail.status)) return detail;
    await new Promise((resolve) => setTimeout(resolve, interval));
  }
}

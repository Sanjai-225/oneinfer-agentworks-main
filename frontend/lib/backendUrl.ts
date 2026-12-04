/*
 * Server-side resolution of the FastAPI backend origin, used by the same-origin proxy (/api/*) and /health.
 *
 *   BACKEND_URL          server-only; preferred (e.g. https://api.example.com)
 *   NEXT_PUBLIC_API_URL  the browser's direct backend URL; reused when BACKEND_URL is not set
 *   local development    http://127.0.0.1:8000
 */

export const LOCAL_BACKEND_URL = 'http://127.0.0.1:8000';

export function resolveBackendUrl(env: Record<string, string | undefined> = process.env): string | null {
  const configured = (env.BACKEND_URL || env.NEXT_PUBLIC_API_URL || '').trim().replace(/\/+$/, '');
  return configured || LOCAL_BACKEND_URL;
}

export const BACKEND_NOT_CONFIGURED =
  'Backend URL is not configured. Set BACKEND_URL (or NEXT_PUBLIC_API_URL) for the frontend and restart it.';

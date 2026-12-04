import { describe, expect, it } from 'vitest';

import { LOCAL_BACKEND_URL, resolveBackendUrl } from '@/lib/backendUrl';

describe('resolveBackendUrl (server-side proxy target)', () => {
  it('prefers the server-only BACKEND_URL and strips trailing slashes', () => {
    expect(resolveBackendUrl({ BACKEND_URL: 'https://api.example.com/', NEXT_PUBLIC_API_URL: 'https://other.example' }))
      .toBe('https://api.example.com');
  });

  it('falls back to NEXT_PUBLIC_API_URL', () => {
    expect(resolveBackendUrl({ NEXT_PUBLIC_API_URL: 'https://api.example.com' })).toBe('https://api.example.com');
  });

  it('uses the local backend when nothing is configured', () => {
    expect(resolveBackendUrl({})).toBe(LOCAL_BACKEND_URL);
    expect(resolveBackendUrl({ BACKEND_URL: '  ' })).toBe(LOCAL_BACKEND_URL);
  });
});

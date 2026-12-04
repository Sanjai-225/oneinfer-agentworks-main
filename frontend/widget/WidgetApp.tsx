import { useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, Loader2 } from 'lucide-react';

import WorkflowList from '@/components/WorkflowList';
import WorkflowEditor from '@/components/editor/WorkflowEditor';
import { api, configureApi } from '@/lib/api';
import { clearSession, setSession } from '@/lib/auth';
import { setHost } from '@/lib/host';

/** The console account's session, as the console's API client holds it. */
export type ConsoleSession = { developerId: string; accessToken: string };

export type WidgetProps = {
  /** AgentWorks' public URL; the backend answers under {apiUrl}/api. */
  apiUrl: string;
  /** Where the console shows AgentWorks, e.g. /console/agentworks. */
  basePath: string;
  /** The app path being shown, e.g. "/" or "/workflows/wf_1". */
  path: string;
  /** Which console this is, so its session is checked with its OneInfer API ("enterprise" or "oneinfer"). */
  issuer: string;
  getSession: () => Promise<ConsoleSession | null>;
  /** Changes the console's URL to basePath + path; the console then sets the element's path. */
  navigate: (path: string, options: { replace: boolean }) => void;
  /** The element that carries data-theme (inside the element's shadow root). */
  root: HTMLElement;
};

type Route = { kind: 'list' } | { kind: 'editor'; id: string | null };

export function parseRoute(path: string): Route {
  const match = /^\/workflows\/([^/?#]+)\/?$/.exec(path);
  if (!match) return { kind: 'list' };
  const id = decodeURIComponent(match[1]);
  return { kind: 'editor', id: id === 'new' ? null : id };
}

const SESSION_ENDED = 'Your OneInfer session has ended. Sign in to the console again.';

/**
 * AgentWorks inside the OneInfer console: signs in as the console's account (no AgentWorks login page), then shows
 * the workflow list or the editor for the console URL. Every mount signs in afresh, so AgentWorks always acts as
 * whoever is signed in to the console.
 */
export default function WidgetApp({ apiUrl, basePath, path, issuer, getSession, navigate, root }: WidgetProps) {
  const [status, setStatus] = useState<'signing-in' | 'ready' | { error: string }>('signing-in');
  // Bumped after signing in again (expired AgentWorks token): remounts the screen so it reloads its data.
  const [generation, setGeneration] = useState(0);
  const [route, setRoute] = useState<Route>(() => parseRoute(path));
  // A path we put in the address bar ourselves (a new workflow got its id): it must not reload the screen.
  const replacedPath = useRef<string | null>(null);
  const signingIn = useRef<Promise<void> | null>(null);

  // Hosted inside the console: links and navigation go through the console's router.
  setHost({
    embedded: true,
    root,
    navigator: {
      href: (p) => `${basePath}${p === '/' ? '' : p}`,
      push: (p) => navigate(p, { replace: false }),
      replaceUrl: (p) => {
        replacedPath.current = p;
        navigate(p, { replace: true });
      },
    },
  });

  useEffect(() => {
    if (path === replacedPath.current) {
      replacedPath.current = null;
      return;
    }
    setRoute(parseRoute(path));
  }, [path]);

  const signIn = useCallback(() => {
    signingIn.current ??= (async () => {
      clearSession();
      const session = await getSession();
      if (!session) throw new Error(SESSION_ENDED);
      const res = await api.oneinferLogin(session.developerId, session.accessToken, issuer);
      setSession(res.access_token, res.user.email);
    })().finally(() => {
      signingIn.current = null;
    });
    return signingIn.current;
  }, [getSession, issuer]);

  useEffect(() => {
    let live = true;
    const fail = (err: unknown) => live && setStatus({ error: (err as Error)?.message || SESSION_ENDED });
    configureApi({
      baseUrl: apiUrl,
      onUnauthorized: () => {
        signIn().then(() => live && setGeneration((g) => g + 1), fail);
      },
    });
    signIn().then(() => live && setStatus('ready'), fail);
    return () => {
      live = false;
      configureApi({ onUnauthorized: null });
      setHost();
    };
  }, [apiUrl, signIn]);

  // Signing in with the console's account is quick and needs no message: just a spinner.
  if (status === 'signing-in') {
    return (
      <div className="flex h-full items-center justify-center p-6" role="status" aria-label="Loading">
        <Loader2 size={16} className="animate-spin text-[var(--text-muted)]" />
      </div>
    );
  }
  if (status !== 'ready') {
    return (
      <div className="flex h-full items-center justify-center p-6">
        <div role="alert" className="flex max-w-md items-start gap-3 text-sm text-[var(--text-primary)]">
          <AlertTriangle size={16} className="mt-0.5 shrink-0 text-amber-400" />
          <p>{status.error}</p>
        </div>
      </div>
    );
  }
  return (
    <div key={generation} className="h-full">
      {route.kind === 'editor' ? (
        <WorkflowEditor workflowId={route.id} />
      ) : (
        <div className="h-full overflow-auto">
          <WorkflowList />
        </div>
      )}
    </div>
  );
}

'use client';

import { useRouter } from 'next/navigation';

import { setHost } from '@/lib/host';

/** On the AgentWorks site, shared components navigate with the Next.js router (lib/host.ts). */
export default function NextNavigation() {
  const router = useRouter();
  // Set during render so links rendered below use it straight away; idempotent.
  setHost({
    navigator: {
      href: (path) => path,
      push: (path) => router.push(path),
      replaceUrl: (path) => window.history.replaceState(null, '', path),
    },
  });
  return null;
}

'use client';

import type { AnchorHTMLAttributes } from 'react';

import { nav } from '@/lib/host';

type Props = Omit<AnchorHTMLAttributes<HTMLAnchorElement>, 'href'> & { to: string };

/** A link to an app path that works on the AgentWorks site and inside the console (see lib/host.ts). */
export default function AppLink({ to, onClick, ...rest }: Props) {
  return (
    <a
      {...rest}
      href={nav().href(to)}
      onClick={(e) => {
        onClick?.(e);
        // New tab / window and modified clicks keep the browser's behaviour.
        if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        e.preventDefault();
        nav().push(to);
      }}
    />
  );
}

import type { Metadata } from 'next';
import './globals.css';
import NextNavigation from '@/components/NextNavigation';
import { THEME_INIT_SCRIPT } from '@/lib/themeScript';

export const metadata: Metadata = {
  title: 'Agentic Flow',
  description: 'Design, run and inspect automation workflows',
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    // One theme (light). The inline script also clears a dark-mode choice saved by older versions.
    <html lang="en" data-theme="light" style={{ colorScheme: 'light' }} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
        <link
          href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500;600&display=swap"
          rel="stylesheet"
        />
      </head>
      <body className="antialiased">
        <NextNavigation />
        {children}
      </body>
    </html>
  );
}

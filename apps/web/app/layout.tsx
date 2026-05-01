import type { Metadata } from 'next';

import './globals.css';

export const metadata: Metadata = {
  title: 'Paper Reading Tool',
  description: 'Local-first paper analysis with translation, QA, and speech practice.',
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}

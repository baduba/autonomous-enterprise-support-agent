import type { Metadata } from "next";
import Script from "next/script";

import { AuthProvider } from "@/lib/auth";
import { I18nProvider } from "@/lib/i18n";

import "./globals.css";

export const metadata: Metadata = {
  title: "AESA — Autonomous Enterprise Support Agent",
  description:
    "Autonomous T0/T1/T2 enterprise support with deterministic policy, human approvals and verifiable outcomes.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="pt-BR" suppressHydrationWarning>
      <head>
        <Script id="aesa-theme" strategy="beforeInteractive">
          {`(function(){try{var s=localStorage.getItem('aesa.theme');var d=s?s==='dark':window.matchMedia('(prefers-color-scheme: dark)').matches;if(d)document.documentElement.classList.add('dark');}catch(e){}})();`}
        </Script>
      </head>
      <body>
        <I18nProvider>
          <AuthProvider>{children}</AuthProvider>
        </I18nProvider>
      </body>
    </html>
  );
}

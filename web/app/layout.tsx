import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import Script from "next/script";

import "@/styles/globals.css";

// next/font downloads the faces at build time and ships them in out/_next/static/media, so the
// exported UI needs no font CDN at runtime (Docker on a LAN, the desktop app offline).
const inter = Inter({ variable: "--font-inter", subsets: ["latin"], axes: ["opsz"] });
const jetbrainsMono = JetBrains_Mono({ variable: "--font-mono-source", subsets: ["latin"] });

export const metadata: Metadata = {
  title: "Banyan",
  description: "Self-hosted social media manager: one draft, every platform.",
};

/**
 * Prerendered once into out/index.html, which the backend serves for every UI path, so nothing here
 * may depend on the request: no cookies(), no headers(). Locale is resolved in the browser
 * (lib/i18n/provider.tsx); the theme class is set below before first paint.
 */
export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html
      lang="zh-CN"
      dir="ltr"
      className={`${inter.variable} ${jetbrainsMono.variable} h-full antialiased`}
      suppressHydrationWarning
    >
      <body className="flex min-h-full flex-col bg-background-full font-sans">
        {/* Apply the stored theme before first paint (key shared with BoardUI's ThemeToggle). */}
        <Script id="banyan-theme" strategy="beforeInteractive">
          {`(function(){try{var t=localStorage.getItem("boardui:theme");var dark=t?t==="dark":window.matchMedia("(prefers-color-scheme: dark)").matches;document.documentElement.classList.toggle("dark",dark)}catch(e){}})();`}
        </Script>
        {children}
      </body>
    </html>
  );
}

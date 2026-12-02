import type { NextConfig } from "next";
import { PHASE_DEVELOPMENT_SERVER } from "next/constants";

// Production has no Node process: `next build` writes a static export to out/, and the FastAPI
// backend serves it on the same port as the API (docs/10 §1, §10). Rewrites cannot exist in an
// export, so only the dev server gets them, to keep the browser same-origin with the backend.
//
// The export is also why `output` is per phase: with `output: "export"` the dev server refuses any
// path that generateStaticParams did not list, which would break every deep link in development.
const backend = `http://127.0.0.1:${process.env.BANYAN_PORT ?? "8010"}`;

export default function config(phase: string): NextConfig {
  const base: NextConfig = {
    turbopack: { root: import.meta.dirname },
    images: { unoptimized: true },
    // `next dev` would otherwise write AGENTS.md and CLAUDE.md here; agent guidance lives in the
    // repository's CLAUDE.md, and Next's own version-matched docs are in node_modules/next/dist/docs.
    agentRules: false,
  };
  if (phase !== PHASE_DEVELOPMENT_SERVER) return { ...base, output: "export" };
  return {
    ...base,
    async rewrites() {
      return [
        { source: "/api/:path*", destination: `${backend}/api/:path*` },
        { source: "/mcp", destination: `${backend}/mcp` },
      ];
    },
  };
}

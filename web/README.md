# banyan web

Next.js 16 (App Router) · React 19 · Tailwind CSS 4 · BoardUI. **Client-rendered and statically
exported** (`output: 'export'`).

> Status: design phase. Routes, component mapping and page designs are in
> [`docs/10-前端设计.md`](../docs/10-前端设计.md); the constraints of static export are in its
> §10.

Layout follows the sibling project kivi-ui: BoardUI source (MIT) under
`components/{base,application,foundations}` with its license file, project components under
`components/banyan/`, generated API types in `lib/api-types.ts`.

The difference from kivi-ui is deliberate: no Node process in production. `pnpm build` writes
`web/out/`, which the backend serves. Dynamic paths go through a catch-all client page
(`app/[[...slug]]/page.tsx`) instead of server-rendered route segments. In development
`pnpm dev` still gives hot reload on port 3010 and proxies `/api/*` and `/mcp` to 8010.

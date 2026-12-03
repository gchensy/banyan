# banyan web

Next.js 16 (App Router) · React 19 · Tailwind CSS 4 · BoardUI. **Client-rendered and statically
exported** (`output: 'export'`).

Routes, component mapping and page designs are in [`docs/10-前端设计.md`](../docs/10-前端设计.md);
the constraints of static export, and how deep links work, are in its §10.

```bash
pnpm install
pnpm dev          # http://127.0.0.1:3010; proxies /api/* and /mcp to the backend on 8010
pnpm typecheck
pnpm build        # static export to out/
pnpm gen:api      # regenerate lib/api-types.ts from a running backend's /api/openapi.json
```

## Layout

| Path | What |
| --- | --- |
| `app/[[...slug]]/page.tsx` | The only page: exported once as `out/index.html`, which the backend serves for every UI path |
| `components/banyan/routes.tsx` | The route table, matched against `usePathname()`; add a screen here |
| `components/banyan/link.tsx` | `AppLink`, `appLink()`, `navigate()`: in-app navigation through `history.pushState` |
| `components/banyan/` | Project components: shell and its nav table (`nav.ts`), auth gate, screens, `materials/`, `contents/` (the editor's columns, drafts, issue copy), `publish/` (job dialog, target cards, manual package, metrics entry), `analytics/`, `settings/` (token and user dialogs, agent-submit copy, audit action labels) |
| `components/banyan/ui/` | Modal, drawer, notices, confirm, empty and error states (React Aria, BoardUI surfaces) |
| `components/{base,application,foundations}` | BoardUI source, MIT, see below |
| `lib/api.ts` · `lib/api-types.ts` | The one fetch client; generated OpenAPI types (do not edit) |
| `lib/queries.ts` | Query keys and shared reads (`useMe`, `usePlatforms`, `useAccounts`, `useMaterials`, `useContents`, `useContent`) |
| `lib/rules.ts` | The editor's instant copy of `rules.py`'s tag composition and counting; the server's validation stays the judge |
| `lib/i18n/` | zh-CN / en messages, the provider, and translations for BoardUI's built-in English copy |
| `styles/` · `utils/` · `hooks/` | BoardUI tokens and helpers; `cx()` for class merging |

Two rules that differ from a server-rendered Next app:

- Navigate inside the app with `AppLink` / `appLink()` / `navigate()`, never `<Link>` or
  `router.push()`; those fetch a per-path payload the export does not have and fall back to a full
  page load.
- Read route parameters from the `params` the route table passes to a screen, never `useParams()`.

Production has no Node process: `pnpm build` writes `out/`, which the backend serves on the same
port as the API. Next's version-matched documentation is in `node_modules/next/dist/docs/`.

## BoardUI

`components/base`, `components/foundations`, `components/application`, `styles/`, `utils/` and
`hooks/` are copied from kivi-ui, which took them from [BoardUI](https://github.com/BoardUI/boardui)
and modified them (CJK font stack, system theme default; marked `kivi-ui:` in the source). BoardUI
is MIT licensed; its license is kept at [`components/BOARDUI-LICENSE`](components/BOARDUI-LICENSE).

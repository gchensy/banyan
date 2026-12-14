# banyan extension

The Banyan Chromium MV3 browser extension (Chrome / Edge): it prefills a platform's publish page in
your own logged-in browser and **never clicks publish** — you review and click publish yourself
(`docs/05-内容与同步发布.md` §5.2, API contract in `docs/09-API设计.md` §2).

## Install or build

### Option A: Download prebuilt zip (recommended)

Download `Banyan-<version>-extension.zip` from [GitHub Releases](https://github.com/gchensy/banyan/releases) and extract it (`manifest.json` is at the archive root, ready for both unpacked loading and Web Store submission). `.github/workflows/extension.yml` builds, tests, and attaches this zip automatically whenever a `v*` tag is pushed.

### Option B: Build from source

```bash
cd extension
pnpm install
pnpm build       # bundles MV3 assets into extension/dist/
```

### Load in Chrome or Edge

1. Open `chrome://extensions` and enable **Developer mode**.
2. Click **Load unpacked** and select the extracted folder (or `extension/dist/`).
3. In Banyan (**Settings → Channels**), create a browser-extension channel to get a one-time pairing
   code (e.g. `K7QM-2XPA`, valid 15 minutes).
4. Click the Banyan extension toolbar icon, enter your Banyan server URL (e.g.
   `http://127.0.0.1:8010`) and pairing code, and approve the host permission prompt for that origin.

## Checks

```bash
cd extension
pnpm lint        # ESLint (also enforces zero chrome.*/network/storage in src/fillers/)
pnpm typecheck   # tsc --noEmit
pnpm test        # Vitest unit & DOM fixture tests
pnpm build       # esbuild bundle to dist/ + dist/THIRD_PARTY_LICENSES.txt
```

## Layout

| Path | Role |
| --- | --- |
| `manifest.json` | MV3 manifest: minimal permissions (`storage`, `alarms`, `scripting`, `notifications`), `host_permissions` limited strictly to the 5 publish domains, `optional_host_permissions` requested per paired Banyan origin. No `cookies`, no `tabs`, no permanent `content_scripts` |
| `src/fillers/` | Pure DOM fill modules (`fill(document, payload, fields, files)`), zero `chrome.*`, network, or storage dependencies; one filler per `(platform, content_type)` keyed like `extension_fills` with field names `title` / `body` / `tags` / `media` / `cover`, plus a safe Markdown-to-HTML converter (`marked` with raw HTML escaped and unsafe URL schemes stripped) |
| `src/background.ts` | MV3 service worker: pairing (`POST /api/v1/extension/pair`), `chrome.alarms` polling (`GET /api/v1/extension/tasks` every 30 s, cleared when unpaired), tab-opening policy, streaming media download, per-tab `chrome.scripting.executeScript` injection, background-tab focus retry, `filled`/`failed` reporting, and conservative `published` URL harvesting |
| `src/tab-policy.ts` | Tab-opening policy helper: immediate tasks (`!task.scheduled`) open immediately; scheduled tasks (`task.scheduled === true`) trigger a system notification and open on click (configurable in popup) |
| `src/media-transfer.ts` | Chunked streaming transfer over `chrome.runtime.Port` for safely passing large videos from the service worker to the content script |
| `src/url-matcher.ts` | Publish-URL allowlist, login-redirect detection, and zero-false-positive published permalink matching |
| `src/content.ts` | Thin glue injected only into the opened publish tab; reassembles streamed media files and invokes the matching filler |
| `src/popup/` | Pairing form, connection status, tab-opening mode selector, unpair, recent tasks, and language switcher (`Auto` / `中文` / `EN`) |
| `src/i18n.ts` | Runtime i18n helper supporting `auto` (browser UI language) plus manual `zh_CN` / `en` override backed by `_locales/` |
| `_locales/{en,zh_CN}/` | Chrome i18n message catalogs (complete parity verified by unit tests) |
| `tests/` | Vitest suite covering DOM fixtures (`tests/fixtures/`), Markdown sanitization, API contract, tab policy, URL matcher, chunked media transfer, background worker lifecycle, and security/purity invariants |
| `spike/` | Dev-only probe kept from the P2 spike (never bundled into `dist/`); see `spike/README.md` |

## Supported fillers (`extension_fills`)

| Platform · Type | Publish page | Filled fields | Technique & notes |
| --- | --- | --- | --- |
| `x` · `dynamic` / `video` | `x.com/compose/post` | `body`, `media` | Synthetic `paste` (`text/plain`) into Draft.js `[role=dialog] [data-testid=tweetTextarea_0]`; `DataTransfer` onto `input[data-testid=fileInput]`. Threads are left for manual copy |
| `bilibili` · `video` | `member.bilibili.com/platform/upload/video/frame` | `media`, `title`, `body`, `tags` | Attaches video first (skipping image-only inputs) so Bilibili mounts the metadata form; native setter for `title`; `execCommand('insertText')` for Quill 1.x `body`; native setter + `Enter` per tag. Cover is left to Bilibili/user |
| `bilibili` · `article` | `member.bilibili.com/platform/upload/text/edit` (`/text/new-edit`) | `title`, `body`, `media` | Locates the same-origin `/york/read-editor` iframe; native setter on `textarea.title-input__inner`; Markdown converted to sanitized HTML and pasted (`text/html` + `text/plain`) into TipTap / ProseMirror; inline images pasted via synthetic file `paste` (`clipboardData.files`) |
| `bilibili` · `dynamic` | `t.bilibili.com/` | `body` | Synthetic `paste` (`text/plain`, with `#tag#` already composed in by Banyan) |
| `zhihu` · `article` | `zhuanlan.zhihu.com/write` | `title`, `body`, `media` | Native setter (+ React `_valueTracker` sync) on `label.WriteIndex-titleInput textarea`; Markdown converted to sanitized HTML and pasted into Draft.js `.public-DraftEditor-content`; inline images uploaded via `.PostEditor input[type="file"][accept*="image/"]` (skipping document-import & cover inputs) |
| `xiaohongshu` · `dynamic` | `creator.xiaohongshu.com/publish/publish?from=menu&target=image` | `media`, `title`, `body` | Uploads up to 18 images first via `input.upload-input[accept*=".jpg"]` so the note form mounts; native setter for `title` (`input.d-text`); synthetic `paste` (`text/plain`, including `#tag#`) into `.tiptap.ProseMirror` |
| `xiaohongshu` · `video` | `creator.xiaohongshu.com/publish/publish?from=menu&target=video` | *(none)* | `extension_fills` is empty until verified; extension opens the publish page and reports `filled` cleanly so copy-guidance works |

## Implementation notes

- **Large media transfer (service worker → content script):** Chromium enforces a 64 MiB JSON IPC
  ceiling on extension messages, so sending a large video in a single `sendMessage` fails or spikes
  memory. Instead, `background.ts` owns the `Bearer` credential, streams
  `GET /api/v1/extension/tasks/{id}/media/{n}` via `ReadableStream`, slices it into **3 MiB** raw
  chunks (~4 MiB base64), and sends each chunk over a dedicated `chrome.runtime.Port` with per-chunk
  `media-ack` backpressure. `content.ts` decodes each chunk into a `BlobPart` and constructs the
  final `File` once `media-end` arrives. The content script never sees the extension credential and
  avoids HTTPS→HTTP mixed-content blocks against localhost Banyan servers.
- **Background tab throttling:** Hidden tabs are throttled after 5 minutes and modal editors may not
  render while hidden (`docs/05` §5.2). If a fill finishes with remaining `unfilled` fields while
  `document.visibilityState === "hidden"`, the service worker keeps the task in `waiting_for_focus`
  and retries only the remaining fields once the user activates that tab (`chrome.tabs.onActivated`)
  or refocuses its browser window (`chrome.windows.onFocusChanged`).
- **Published link capture & minimal permissions:** `host_permissions` covers only the 5 publish
  domains and omits `"tabs"` (no browsing-history access). Automatic `published` URL capture
  therefore observes post redirects within those 5 hosts (`x.com/<user>/status/<id>`,
  `t.bilibili.com/<id>`, `zhuanlan.zhihu.com/p/<id>`), while off-host redirects
  (`www.bilibili.com`, `www.xiaohongshu.com`) use manual backfill in Banyan's Publish Center
  (`docs/05` §5.2). The paired Banyan origin is granted via `chrome.permissions.request` at pairing
  time and revoked on unpair. All API fetches use `credentials: "omit"`, cookies are never accessed
  (`document.cookie` and `chrome.cookies` are forbidden by ESLint and invariant tests), popup
  control messages reject senders from web tabs (`sender.tab != null`), and fillers never call
  `.click()`.

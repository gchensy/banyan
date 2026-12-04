# banyan extension

The Banyan browser extension (Chromium MV3): it fills a platform's publish page in your own logged-in
browser and never publishes; you click publish yourself (`docs/05-内容与同步发布.md` §5.2, the API in
`docs/09-API设计.md` §2).

**Status: not built yet.** Only `spike/`, the dev-only probe the P2 spike used, is here. Which fields each
page fills, and how, is in docs/05 §5.2 ("P2 spike 结论") and the registry's `extension_fills`.

Planned layout:

| Path | Role |
| --- | --- |
| `src/fillers/` | The fill logic, independent of any channel: `fill(document, payload, fields, files)` returns which fields it filled and which it could not. One filler per (platform, content type), keyed like `extension_fills`, using the field names `title` / `body` / `tags` / `media` / `cover`. No `chrome.*`, no network, no storage; tested against saved page fixtures |
| `src/background.ts` | Service worker: pairing (asks for an optional host permission for the Banyan origin, then `POST /api/v1/extension/pair`), a `chrome.alarms` poll of `GET /extension/tasks` every 30 s, opening `publish_url`, downloading media, injecting the content script into that tab only, reporting `filled` / `failed` / `published` |
| `src/content.ts` | The glue that hands a task to its filler |
| popup | Pairing status and recent tasks; strings in `_locales/zh_CN` and `_locales/en` |

`host_permissions` stay the publish pages' domains plus the paired Banyan origin; it reads no cookies and
never clicks publish.

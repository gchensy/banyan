# fill spike probe (dev only)

The throwaway probe used for the P2 spike in `docs/05-内容与同步发布.md` §5.2: it tries filling each
platform's publish page with test data, one field and one technique at a time, so you can see what the
page's own state does (counters, the publish button, the editor's structure). **It is not the Banyan
extension and is never shipped.** Its results are in the registry's `extension_fills`.

What it will not do, by construction:

- click or key-press anything whose label contains 发布 / 发表 / 投稿 / 提交 / 发帖 / 发送 / 定时 /
  publish / submit / tweet / schedule, or is exactly Post / Post all / Reply / Repost, or whose class or
  `data-testid` is `tweetButton`, `submit` or `publish` as a word; no Ctrl / Meta / Alt keys; no Enter on x.com
- read cookies or storage, or log in
- run code it is sent: commands are a fixed vocabulary (below) from a server bound to 127.0.0.1:8021

## Run it

```bash
./make-media.sh                 # test images and videos into media/ (ffmpeg + a CJK font)
python3 server.py               # 127.0.0.1:8021: hands out commands, collects results in results.jsonl
```

1. In your own Chrome or Edge, log in to the platforms. Never give anyone the passwords.
2. `chrome://extensions` → Developer mode → **Load unpacked** → pick `extension/spike/ext`. (Branded
   Chrome ignores `--load-extension` since version 137, so this step is by hand.)
3. Open the popup and click **全部打开**: the seven publish pages open in background tabs, each with a green
   "Banyan spike · <id>" badge at the bottom left once connected.
4. Drive it:

```bash
python3 cmd.py clients                                             # connected pages and their ids
python3 cmd.py '{"cid":"<id>","op":"describe","args":{"buttons":true}}'
python3 cmd.py '{"cid":"<id>","op":"editor","args":{"sel":"[role=dialog] [data-testid=tweetTextarea_0]","how":"paste-text","text":"Banyan 预填测试"}}'
python3 cmd.py '{"cid":"<id>","op":"files","args":{"sel":"[data-testid=fileInput]","media":["test-16x9.jpg"]}}'
python3 cmd.py '{"cid":"<id>","frame":"sub","op":"setValue","args":{"sel":"textarea.title-input__inner","value":"…"}}'
```

A command goes to the page whose id (`cid`) or URL substring (`target`) matches; pages inside iframes (B站
专栏's editor at `/york/read-editor`) need `"frame": "sub"`.

| op | does |
| --- | --- |
| `describe` · `outline` · `query` · `findText` · `read` · `env` | report inputs, editors, buttons and the DOM shape, with short excerpts of their text and values |
| `wait` | until a selector (optionally with text) appears |
| `setValue` | input / textarea: `how` = `proto` (native setter + `input`/`change`), `exec` (`execCommand('insertText')`), `direct` |
| `editor` | contenteditable: `how` = `paste-text`, `paste-html`, `insertText`, `insertHTML`, `insertLines`, `beforeinput`, `textContent`, `innerHTML`; reads the editor back |
| `files` · `drop` · `pasteFiles` | put media into a file input (DataTransfer + `change`), a drop zone, or an editor's paste |
| `armChooser` · `chooserLog` | for upload boxes that create their `<input type=file>` only when clicked: a MAIN-world hook hands it the files instead of opening the dialog (then `click` the box). Untested on a real page |
| `click` · `key` | guarded as above |

## Things that bite

- **Background tabs are throttled.** After 5 minutes hidden, a tab's timers run about once a minute and
  modal UIs may not render: commands time out. Use freshly opened tabs, or bring the tab to the front.
- Reloading the extension orphans the content scripts in open tabs: reopen the pages from the popup.
- Putting a file into an upload box sends it to the platform (unpublished). 知乎 and B站专栏 may auto-save a
  draft. Close the tabs without publishing and delete the drafts.
- `results.jsonl` holds page structure from your logged-in accounts. It is gitignored; never commit it,
  and never commit screenshots of these pages.

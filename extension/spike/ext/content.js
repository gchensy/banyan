// Banyan fill spike: a fixed vocabulary of probe commands, fetched from the local spike server through the
// service worker. Reads the DOM and fills with test data; never clicks anything that publishes, never reads
// cookies or storage.
(() => {
  if (window.__banyanSpike) return;
  window.__banyanSpike = true;
  const CID = Math.random().toString(36).slice(2, 8);
  const FRAME = window === window.top ? 'top' : 'sub';
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  // ---- safety: nothing that publishes is ever clicked or key-pressed ----
  const BLOCK_WORDS = /发布|发表|投稿|提交|发帖|发送|定时|publish|submit|tweet|schedule/i;
  const BLOCK_EXACT = /^(post|post all|reply|repost)$/i;
  // Whole words only: B站's tool buttons sit in "bili-dyn-publishing__tools__item".
  const BLOCK_ATTR = /tweetButton|(^|[\s_-])(submit|publish)([\s_-]|$)/i;
  function blockedReason(el) {
    const cands = [el, el.closest('button, [role=button], a, label, [role=tab], [role=menuitem]')].filter(Boolean);
    for (const e of cands) {
      const label = [e.innerText, e.value, e.getAttribute('aria-label'), e.getAttribute('title')]
        .filter((v) => typeof v === 'string')
        .map((v) => v.trim())
        .join(' | ');
      if (BLOCK_WORDS.test(label) || label.split(' | ').some((p) => BLOCK_EXACT.test(p))) return `label: ${label.slice(0, 60)}`;
      const attrs = [e.getAttribute('data-testid'), e.getAttribute('class'), e.getAttribute('type') === 'submit' ? 'submit' : '']
        .filter(Boolean)
        .join(' ');
      if (BLOCK_ATTR.test(attrs)) return `attrs: ${attrs.slice(0, 60)}`;
    }
    return null;
  }

  // ---- DOM helpers (walk open shadow roots too) ----
  function deepAll(sel, root = document) {
    const out = [...root.querySelectorAll(sel)];
    for (const host of root.querySelectorAll('*')) if (host.shadowRoot) out.push(...deepAll(sel, host.shadowRoot));
    return out;
  }
  function pick(sel, { index = 0, text, exact = false, visible = false } = {}) {
    let els = deepAll(sel);
    if (visible) els = els.filter(isVisible);
    if (text != null) els = els.filter((e) => {
      const t = (e.innerText || e.value || e.getAttribute('aria-label') || '').trim();
      return exact ? t === text : t.includes(text);
    });
    return els[index] || null;
  }
  function isVisible(el) {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }
  function cssPath(el) {
    const parts = [];
    for (let e = el, i = 0; e && e.nodeType === 1 && i < 6; e = e.parentElement, i++) {
      let p = e.tagName.toLowerCase();
      if (e.id) { parts.unshift(`${p}#${e.id}`); break; }
      const cls = [...e.classList].slice(0, 3).join('.');
      if (cls) p += `.${cls}`;
      parts.unshift(p);
    }
    return parts.join(' > ');
  }
  const ATTRS = ['id', 'class', 'name', 'type', 'placeholder', 'accept', 'multiple', 'maxlength', 'aria-label',
    'data-testid', 'contenteditable', 'role', 'data-placeholder', 'title', 'src', 'href', 'disabled', 'aria-disabled'];
  function info(el, withText = false) {
    const r = el.getBoundingClientRect();
    const o = { tag: el.tagName.toLowerCase(), path: cssPath(el) };
    for (const a of ATTRS) { const v = el.getAttribute(a); if (v != null) o[a] = v.slice(0, 120); }
    o.vis = r.width > 0 && r.height > 0;
    o.rect = [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)];
    if (withText) o.text = (el.innerText || '').trim().slice(0, 50);
    if ((el.tagName === 'INPUT' && el.type !== 'file') || el.tagName === 'TEXTAREA') o.value = String(el.value).slice(0, 120);
    if (el.tagName === 'INPUT' && el.type === 'file') o.files = el.files ? el.files.length : 0;
    if (el.isContentEditable) o.editorText = (el.innerText || '').slice(0, 200);
    return o;
  }
  function outline(el, depth, withText, budget) {
    if (budget.n-- <= 0) return '…';
    let s = el.tagName.toLowerCase();
    if (el.id) s += `#${el.id}`;
    const cls = [...el.classList].slice(0, 4).join('.');
    if (cls) s += `.${cls}`;
    for (const a of ['type', 'placeholder', 'contenteditable', 'role', 'data-testid', 'aria-label', 'accept', 'maxlength']) {
      const v = el.getAttribute(a);
      if (v != null) s += `[${a}=${v.slice(0, 40)}]`;
    }
    const own = [...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent.trim()).join(' ').trim();
    if (withText && own) s += ` "${own.slice(0, 30)}"`;
    if (depth <= 0 || !el.children.length) return s + (el.children.length ? ` (+${el.children.length})` : '');
    return { [s]: [...el.children].map((c) => outline(c, depth - 1, withText, budget)) };
  }
  function caretToEnd(el) {
    el.focus();
    const sel = getSelection();
    const range = document.createRange();
    range.selectNodeContents(el);
    range.collapse(false);
    sel.removeAllRanges();
    sel.addRange(range);
  }
  function selectAllIn(el) {
    el.focus();
    const sel = getSelection();
    const range = document.createRange();
    range.selectNodeContents(el);
    sel.removeAllRanges();
    sel.addRange(range);
  }
  async function getFile(name) {
    const r = await chrome.runtime.sendMessage({ type: 'media', name });
    if (!r || r.__error) throw new Error(`media ${name}: ${r && r.__error}`);
    const bin = atob(r.b64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return new File([bytes], name, { type: r.mime, lastModified: Date.now() });
  }
  function need(el, sel) {
    if (!el) throw new Error(`not found: ${sel}`);
    return el;
  }

  // ---- the command vocabulary ----
  const ops = {
    async describe({ within, buttons = false, text = true }) {
      const root = within ? need(pick(within), within) : document;
      const sel = 'input, textarea, select, [contenteditable=""], [contenteditable="true"], [role=textbox], iframe' +
        (buttons ? ', button, [role=button], [role=tab]' : '');
      const els = (root === document ? deepAll(sel) : [...root.querySelectorAll(sel)]).slice(0, 200);
      return { title: document.title, count: els.length, els: els.map((e) => info(e, text)) };
    },
    async outline({ sel = 'body', depth = 5, text = false, max = 400, index = 0 }) {
      const el = need(pick(sel, { index }), sel);
      return outline(el, depth, text, { n: max });
    },
    async query({ sel, text = true, max = 40 }) {
      return deepAll(sel).slice(0, max).map((e) => info(e, text));
    },
    async findText({ text, sel = '*', max = 20 }) {
      // Smallest elements whose text contains `text`.
      const hits = deepAll(sel).filter((e) => (e.innerText || '').includes(text));
      const leaves = hits.filter((e) => ![...e.children].some((c) => (c.innerText || '').includes(text)));
      return leaves.slice(0, max).map((e) => info(e, true));
    },
    async read({ sel, index = 0, html = false }) {
      const el = need(pick(sel, { index }), sel);
      const o = info(el, true);
      o.innerText = (el.innerText || '').slice(0, 1500);
      if (html) o.html = el.innerHTML.slice(0, 3000);
      return o;
    },
    async wait({ sel, timeout = 15000, text }) {
      const end = Date.now() + timeout;
      while (Date.now() < end) {
        const el = pick(sel, { text });
        if (el) return info(el, true);
        await sleep(300);
      }
      return { timeout: true };
    },
    async setValue({ sel, index = 0, value, how = 'proto', events = ['input', 'change'], blur = true, wait = 600 }) {
      const el = need(pick(sel, { index }), sel);
      el.focus();
      if (how === 'proto') {
        const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
        Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, value);
      } else if (how === 'exec') {
        el.select();
        document.execCommand('insertText', false, value);
      } else {
        el.value = value;
      }
      if (how !== 'exec')
        for (const e of events)
          el.dispatchEvent(e === 'input'
            ? new InputEvent('input', { bubbles: true, inputType: 'insertText', data: value })
            : new Event(e, { bubbles: true }));
      if (blur) el.blur();
      await sleep(wait);
      return info(el, true);
    },
    async editor({ sel, index = 0, how, text = '', html = '', clear = false, wait = 1000, readHtml = false, at = 'end' }) {
      const el = need(pick(sel, { index }), sel);
      if (clear) { selectAllIn(el); document.execCommand('delete'); await sleep(200); }
      if (at === 'end') caretToEnd(el); else el.focus();
      let ret;
      if (how === 'paste-text' || how === 'paste-html') {
        const dt = new DataTransfer();
        dt.setData('text/plain', text);
        if (how === 'paste-html') dt.setData('text/html', html);
        ret = el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true }));
      } else if (how === 'insertText') {
        ret = document.execCommand('insertText', false, text);
      } else if (how === 'insertHTML') {
        ret = document.execCommand('insertHTML', false, html);
      } else if (how === 'insertLines') {
        // One insertText per line, with insertParagraph between: closest to typing Enter.
        const lines = text.split('\n');
        ret = [];
        lines.forEach((line, i) => {
          if (i > 0) ret.push(document.execCommand('insertParagraph'));
          if (line) ret.push(document.execCommand('insertText', false, line));
        });
      } else if (how === 'beforeinput') {
        const dt = new DataTransfer();
        dt.setData('text/plain', text);
        ret = el.dispatchEvent(new InputEvent('beforeinput', {
          inputType: 'insertFromPaste', dataTransfer: dt, bubbles: true, cancelable: true }));
      } else if (how === 'textContent') {
        el.textContent = text;
        ret = el.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: text }));
      } else if (how === 'innerHTML') {
        el.innerHTML = html;
        ret = el.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText' }));
      } else throw new Error(`unknown how ${how}`);
      await sleep(wait);
      const o = { ret, text: (el.innerText || '').slice(0, 1500), children: el.childElementCount, focused: document.activeElement === el };
      if (readHtml) o.html = el.innerHTML.slice(0, 3000);
      return o;
    },
    async files({ sel, index = 0, media, events = ['change'], wait = 1500 }) {
      const el = need(pick(sel, { index }), sel);
      const files = [];
      for (const m of media) files.push(await getFile(m));
      const dt = new DataTransfer();
      files.forEach((f) => dt.items.add(f));
      el.files = dt.files;
      for (const e of events) el.dispatchEvent(new Event(e, { bubbles: true }));
      await sleep(wait);
      return { set: el.files.length, input: info(el) };
    },
    async drop({ sel, index = 0, media, wait = 1500 }) {
      const el = need(pick(sel, { index }), sel);
      const dt = new DataTransfer();
      for (const m of media) dt.items.add(await getFile(m));
      const r = {};
      for (const type of ['dragenter', 'dragover', 'drop'])
        r[type] = el.dispatchEvent(new DragEvent(type, { dataTransfer: dt, bubbles: true, cancelable: true }));
      await sleep(wait);
      return r;
    },
    async pasteFiles({ sel, index = 0, media, wait = 1500 }) {
      const el = need(pick(sel, { index }), sel);
      caretToEnd(el);
      const dt = new DataTransfer();
      for (const m of media) dt.items.add(await getFile(m));
      const r = el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true }));
      await sleep(wait);
      return { dispatched: r, text: (el.innerText || '').slice(0, 300) };
    },
    async click({ sel, index = 0, text, exact = false, visible = true, wait = 800 }) {
      const el = need(pick(sel, { index, text, exact, visible }), `${sel} ${text || ''}`);
      const why = blockedReason(el);
      if (why) return { blocked: why };
      el.scrollIntoView({ block: 'center' });
      el.click();
      await sleep(wait);
      return { clicked: info(el, true) };
    },
    async key({ sel, index = 0, key = 'Enter', code, keyCode = 13, wait = 500 }) {
      if (!['Enter', 'Tab', 'Escape', 'Backspace', ' ', 'ArrowDown', 'ArrowUp'].includes(key)) return { blocked: 'key' };
      if (location.host === 'x.com' && key === 'Enter') return { blocked: 'Enter on x.com' };
      const el = need(pick(sel, { index }), sel);
      el.focus();
      const init = { key, code: code || (key === ' ' ? 'Space' : key), keyCode, which: keyCode, bubbles: true, cancelable: true };
      const r = {};
      for (const t of ['keydown', 'keypress', 'keyup']) r[t] = el.dispatchEvent(new KeyboardEvent(t, init));
      await sleep(wait);
      return r;
    },
    async env() {
      return { href: location.href, title: document.title, visibility: document.visibilityState,
        focus: document.hasFocus(), frame: FRAME, w: innerWidth, h: innerHeight };
    },
    // Upload boxes that create their <input type=file> on the fly and click() it: a MAIN-world hook
    // swaps the file dialog for our files, then we click the box (guarded like any click).
    async armChooser({ media }) {
      const r = await chrome.runtime.sendMessage({ type: 'armMain' });
      if (!r || r.__error) throw new Error(`armMain: ${r && r.__error}`);
      const files = [];
      for (const m of media) files.push(await getFile(m));
      window.postMessage({ __banyanSpikeFiles: files }, location.origin);
      await sleep(200);
      return { armed: files.length };
    },
    async chooserLog() {
      return document.documentElement.dataset.banyanChooser || null;
    },
    async scroll({ sel, index = 0 }) {
      need(pick(sel, { index }), sel).scrollIntoView({ block: 'center' });
      return true;
    },
    async sleep({ ms = 1000 }) { await sleep(ms); return true; },
  };

  async function run(cmd) {
    const fn = ops[cmd.op];
    if (!fn) throw new Error(`unknown op ${cmd.op}`);
    return fn(cmd.args || {});
  }

  if (FRAME === 'top') {
    const badge = document.createElement('div');
    badge.textContent = `Banyan spike · ${CID}`;
    badge.style.cssText = 'position:fixed;left:6px;bottom:6px;z-index:2147483647;font:11px system-ui;' +
      'background:#2f855a;color:#fff;padding:2px 6px;border-radius:4px;pointer-events:none;opacity:.85';
    document.documentElement.appendChild(badge);
  }

  (async function loop() {
    for (;;) {
      let cmd = null;
      try {
        cmd = await chrome.runtime.sendMessage({ type: 'poll', href: location.href, frame: FRAME, cid: CID });
      } catch (e) {
        if (String(e).includes('context invalidated')) return; // extension reloaded: this tab needs a reload
      }
      if (cmd && !cmd.__error && cmd.op) {
        let result;
        try { result = await run(cmd); } catch (e) { result = { error: String((e && e.message) || e) }; }
        try {
          await chrome.runtime.sendMessage({ type: 'result', id: cmd.id, cid: CID, href: location.href, frame: FRAME, result });
        } catch {}
        continue;
      }
      await sleep(1000);
    }
  })();
})();

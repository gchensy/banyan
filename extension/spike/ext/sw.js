// Relays the content scripts' polls and results to the local spike server (127.0.0.1:8021).
const SERVER = 'http://127.0.0.1:8021';

function toBase64(buf) {
  const bytes = new Uint8Array(buf);
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

async function handle(msg, sender) {
  if (msg.type === 'poll') {
    const q = new URLSearchParams({ href: msg.href, frame: msg.frame, cid: msg.cid, tab: String(sender.tab?.id ?? '') });
    const r = await fetch(`${SERVER}/poll?${q}`);
    return r.status === 200 ? r.json() : null;
  }
  if (msg.type === 'result') {
    await fetch(`${SERVER}/result`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(msg) });
    return true;
  }
  if (msg.type === 'media') {
    const r = await fetch(`${SERVER}/media/${encodeURIComponent(msg.name)}`);
    if (!r.ok) throw new Error(`media ${msg.name}: ${r.status}`);
    return { mime: r.headers.get('content-type'), b64: toBase64(await r.arrayBuffer()) };
  }
  if (msg.type === 'armMain') {
    await chrome.scripting.executeScript({
      target: { tabId: sender.tab.id, frameIds: [sender.frameId] },
      world: 'MAIN',
      func: () => {
        if (window.__banyanChooser) return;
        window.__banyanChooser = true;
        let pending = null;
        window.addEventListener('message', (e) => {
          if (e.source === window && e.data && e.data.__banyanSpikeFiles) pending = e.data.__banyanSpikeFiles;
        });
        const mark = (s) => { document.documentElement.dataset.banyanChooser = s; };
        const take = (input) => {
          if (!pending || input.type !== 'file') return false;
          const dt = new DataTransfer();
          pending.forEach((f) => dt.items.add(f));
          pending = null;
          input.files = dt.files;
          input.dispatchEvent(new Event('input', { bubbles: true }));
          input.dispatchEvent(new Event('change', { bubbles: true }));
          mark(`took ${dt.files.length} accept=${input.accept} attached=${input.isConnected}`);
          return true;
        };
        const click = HTMLInputElement.prototype.click;
        HTMLInputElement.prototype.click = function () { if (!take(this)) return click.call(this); };
        const picker = HTMLInputElement.prototype.showPicker;
        if (picker) HTMLInputElement.prototype.showPicker = function () { if (!take(this)) return picker.call(this); };
        mark('armed');
      },
    });
    return true;
  }
  if (msg.type === 'ping') {
    const r = await fetch(`${SERVER}/clients`);
    return r.ok ? r.json() : null;
  }
  return null;
}

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  handle(msg, sender).then(reply, (e) => reply({ __error: String(e) }));
  return true;
});

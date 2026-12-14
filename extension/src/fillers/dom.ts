/**
 * Pure DOM manipulation helpers used by fillers (docs/05 §5.2).
 *
 * Strictly three verified techniques from the P2/real-host spikes:
 *   1. Native input/textarea value setter (+ React _valueTracker sync) + input/change events.
 *   2. Contenteditable editors: synthetic ClipboardEvent("paste") for Draft.js (X, Zhihu),
 *      ProseMirror/TipTap (Bilibili article text & images, Xiaohongshu), and Bilibili dynamic;
 *      execCommand("insertText") for Quill 1.x.
 *   3. File upload inputs: DataTransfer + input.files + change event.
 *
 * Fillers never click publish/submit buttons, never touch cookies, and never call chrome.* or fetch.
 */

export function sleep(ms: number): Promise<void> {
  if (ms <= 0) return Promise.resolve();
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export function deepQuerySelectorAll<T extends Element = Element>(
  root: Document | ShadowRoot | Element,
  selector: string,
): T[] {
  const out: T[] = [];
  const matches = root.querySelectorAll<T>(selector);
  for (let i = 0; i < matches.length; i++) {
    const el = matches[i];
    if (el) out.push(el);
  }
  const all = root.querySelectorAll("*");
  for (let i = 0; i < all.length; i++) {
    const host = all[i];
    if (host?.shadowRoot) {
      out.push(...deepQuerySelectorAll<T>(host.shadowRoot, selector));
    }
  }
  return out;
}

export function deepQuerySelector<T extends Element = Element>(
  root: Document | ShadowRoot | Element,
  selector: string,
): T | null {
  const direct = root.querySelector<T>(selector);
  if (direct) return direct;
  const all = root.querySelectorAll("*");
  for (let i = 0; i < all.length; i++) {
    const host = all[i];
    if (host?.shadowRoot) {
      const found = deepQuerySelector<T>(host.shadowRoot, selector);
      if (found) return found;
    }
  }
  return null;
}

export function queryFirst<T extends Element = Element>(
  doc: Document,
  selectors: readonly string[],
  predicate?: (el: T) => boolean,
): T | null {
  for (const selector of selectors) {
    const candidates = deepQuerySelectorAll<T>(doc, selector);
    for (const el of candidates) {
      if (!predicate || predicate(el)) return el;
    }
  }
  return null;
}

export async function waitForAny<T extends Element = Element>(
  doc: Document,
  selectors: readonly string[],
  timeoutMs: number,
  pollIntervalMs: number,
  predicate?: (el: T) => boolean,
): Promise<T | null> {
  const immediate = queryFirst<T>(doc, selectors, predicate);
  if (immediate) return immediate;
  if (timeoutMs <= 0) return null;

  const deadline = Date.now() + timeoutMs;
  const interval = Math.max(10, pollIntervalMs);
  while (Date.now() < deadline) {
    await sleep(Math.min(interval, Math.max(1, deadline - Date.now())));
    const found = queryFirst<T>(doc, selectors, predicate);
    if (found) return found;
  }
  return null;
}

export function isEditableElement(el: Element): el is HTMLElement {
  const attr = el.getAttribute("contenteditable");
  if (attr === "false") return false;
  if (attr === "" || attr === "true" || attr === "plaintext-only") return true;
  return (el as HTMLElement).isContentEditable === true;
}

function viewOf(el: Element): typeof globalThis {
  return (el.ownerDocument.defaultView as unknown as typeof globalThis | null) ?? globalThis;
}

/**
 * Sets an <input> or <textarea> value via the native prototype setter so React/Vue
 * value trackers notice the change, then dispatches input and change events.
 */
export function setNativeValue(
  el: HTMLInputElement | HTMLTextAreaElement,
  value: string,
  options?: { blur?: boolean },
): void {
  const win = viewOf(el);
  el.focus();
  const prevValue = el.value;
  const proto =
    el.tagName === "TEXTAREA" ? win.HTMLTextAreaElement.prototype : win.HTMLInputElement.prototype;
  const descriptor = Object.getOwnPropertyDescriptor(proto, "value");
  if (descriptor?.set) {
    descriptor.set.call(el, value);
  } else {
    el.value = value;
  }

  // React 16+ attaches an internal `_valueTracker` on controlled inputs/textareas (e.g. Zhihu title).
  // Resetting its tracked last value ensures the upcoming `input` event triggers React's onChange.
  const tracker = (el as unknown as { _valueTracker?: { setValue?: (v: string) => void } })
    ._valueTracker;
  if (tracker && typeof tracker.setValue === "function") {
    tracker.setValue(prevValue === value ? "" : prevValue);
  }

  const InputEventCtor = win.InputEvent ?? win.Event;
  try {
    el.dispatchEvent(
      new InputEventCtor("input", {
        bubbles: true,
        inputType: "insertText",
        data: value,
      } as InputEventInit),
    );
  } catch {
    el.dispatchEvent(new win.Event("input", { bubbles: true }));
  }
  el.dispatchEvent(new win.Event("change", { bubbles: true }));

  if (options?.blur !== false) {
    el.blur();
  }
}

export function focusAndCaretToEnd(el: HTMLElement): void {
  el.focus();
  const doc = el.ownerDocument;
  const win = doc.defaultView;
  const sel = win?.getSelection?.();
  if (!sel || typeof doc.createRange !== "function") return;
  try {
    const range = doc.createRange();
    range.selectNodeContents(el);
    range.collapse(false);
    sel.removeAllRanges();
    sel.addRange(range);
  } catch {
    // Some detached or synthetic DOMs reject selection updates; focus alone is sufficient.
  }
}

export function selectAllInElement(el: HTMLElement): void {
  el.focus();
  const doc = el.ownerDocument;
  const win = doc.defaultView;
  const sel = win?.getSelection?.();
  if (!sel || typeof doc.createRange !== "function") return;
  try {
    const range = doc.createRange();
    range.selectNodeContents(el);
    sel.removeAllRanges();
    sel.addRange(range);
  } catch {
    // Ignore selection errors in synthetic DOMs.
  }
}

function createDataTransfer(win: typeof globalThis): DataTransfer {
  const Ctor = win.DataTransfer ?? globalThis.DataTransfer;
  return new Ctor();
}

/**
 * Dispatches a synthetic paste event carrying plain text (and optionally HTML).
 * Used for Draft.js (X), TipTap/ProseMirror (Bilibili article), and Bilibili dynamic.
 */
export function dispatchSyntheticPaste(
  el: HTMLElement,
  data: { text: string; html?: string },
): boolean {
  const win = viewOf(el);
  focusAndCaretToEnd(el);

  const dt = createDataTransfer(win);
  dt.setData("text/plain", data.text);
  if (data.html !== undefined) {
    dt.setData("text/html", data.html);
  }

  let event: Event;
  const ClipboardEventCtor = win.ClipboardEvent ?? globalThis.ClipboardEvent;
  if (typeof ClipboardEventCtor === "function") {
    event = new ClipboardEventCtor("paste", {
      clipboardData: dt,
      bubbles: true,
      cancelable: true,
    });
    // Some synthetic DOM implementations ignore clipboardData in the constructor init.
    if (!("clipboardData" in event) || (event as ClipboardEvent).clipboardData == null) {
      Object.defineProperty(event, "clipboardData", { value: dt, configurable: true });
    }
  } else {
    event = new win.Event("paste", { bubbles: true, cancelable: true });
    Object.defineProperty(event, "clipboardData", { value: dt, configurable: true });
  }

  el.dispatchEvent(event);
  return true;
}

/**
 * Dispatches a synthetic paste event carrying one or more Files (e.g. inline images
 * pasted into Bilibili article's TipTap / ProseMirror editor).
 */
export function dispatchSyntheticFilePaste(el: HTMLElement, files: readonly File[]): boolean {
  if (files.length === 0) return false;
  const win = viewOf(el);
  focusAndCaretToEnd(el);

  const dt = createDataTransfer(win);
  for (const file of files) {
    dt.items.add(file);
  }

  let event: Event;
  const ClipboardEventCtor = win.ClipboardEvent ?? globalThis.ClipboardEvent;
  if (typeof ClipboardEventCtor === "function") {
    event = new ClipboardEventCtor("paste", {
      clipboardData: dt,
      bubbles: true,
      cancelable: true,
    });
    if (!("clipboardData" in event) || (event as ClipboardEvent).clipboardData == null) {
      Object.defineProperty(event, "clipboardData", { value: dt, configurable: true });
    }
  } else {
    event = new win.Event("paste", { bubbles: true, cancelable: true });
    Object.defineProperty(event, "clipboardData", { value: dt, configurable: true });
  }

  el.dispatchEvent(event);
  return true;
}

/**
 * Inserts text into a contenteditable editor using document.execCommand("insertText").
 * Verified in P2 spike for Quill 1.x (Bilibili video description), which ignores synthetic paste.
 */
export function insertTextViaExecCommand(el: HTMLElement, text: string): boolean {
  const doc = el.ownerDocument;
  if (typeof doc.execCommand !== "function") {
    return false;
  }

  const existing = (el.textContent ?? "").trim();
  if (existing.length > 0) {
    selectAllInElement(el);
    try {
      doc.execCommand("delete");
    } catch {
      // Ignore if delete command is not supported.
    }
  }

  focusAndCaretToEnd(el);
  try {
    return doc.execCommand("insertText", false, text);
  } catch {
    return false;
  }
}

/**
 * Assigns Files onto an <input type="file"> using DataTransfer and fires change.
 */
export function setFileInputFiles(input: HTMLInputElement, files: readonly File[]): boolean {
  if (files.length === 0) return false;
  const win = viewOf(input);
  const dt = createDataTransfer(win);
  for (const file of files) {
    dt.items.add(file);
  }
  try {
    input.files = dt.files;
  } catch {
    // Fallback for synthetic DOMs where input.files is read-only unless redefined.
    Object.defineProperty(input, "files", {
      value: dt.files,
      configurable: true,
      writable: true,
    });
  }
  // Verify assignment BEFORE dispatching `change`: React/Vue upload handlers commonly
  // reset `input.value = ""` inside `onChange` after reading `event.target.files`.
  const assigned = (input.files?.length ?? 0) === files.length;
  if (!assigned) return false;
  input.dispatchEvent(new win.Event("change", { bubbles: true }));
  return true;
}

/**
 * Dispatches Enter key events on a tag input (used only on Bilibili video tag input, never on X).
 */
export function dispatchEnterKey(el: HTMLElement): void {
  const win = viewOf(el);
  el.focus();
  const KeyboardEventCtor = win.KeyboardEvent ?? globalThis.KeyboardEvent;
  const init: KeyboardEventInit = {
    key: "Enter",
    code: "Enter",
    keyCode: 13,
    which: 13,
    bubbles: true,
    cancelable: true,
  };
  for (const type of ["keydown", "keypress", "keyup"] as const) {
    el.dispatchEvent(new KeyboardEventCtor(type, init));
  }
}

/**
 * Finds accessible same-origin iframe Documents inside `doc`, preferring iframes whose
 * `src` includes `srcHint` (e.g. "/york/read-editor" for Bilibili article).
 */
export function findSameOriginIframeDocuments(doc: Document, srcHint?: string): Document[] {
  const iframes = deepQuerySelectorAll<HTMLIFrameElement>(doc, "iframe");
  const prioritized: Document[] = [];
  const rest: Document[] = [];

  for (const iframe of iframes) {
    let subDoc: Document | null;
    try {
      subDoc = iframe.contentDocument;
    } catch {
      // Cross-origin iframe; inaccessible from this frame.
      continue;
    }
    if (!subDoc) continue;
    const src = iframe.getAttribute("src") ?? "";
    if (srcHint && src.includes(srcHint)) {
      prioritized.push(subDoc);
    } else {
      rest.push(subDoc);
    }
  }

  return [...prioritized, ...rest];
}

/**
 * Content script glue: injected ONLY into the publish tab opened by Banyan's
 * service worker via `chrome.scripting.executeScript`.
 *
 * Receives chunked media files and the frozen task payload over a dedicated
 * `chrome.runtime.Port`, delegates to the pure DOM filler under `src/fillers/`,
 * and sends back `{ filled, unfilled, visibilityState, tabUrl }`.
 *
 * Never holds credentials, never makes network requests, never reads cookies,
 * and never clicks publish/submit.
 */

import { fill } from "./fillers/index.js";
import { MediaTransferAssembler } from "./media-transfer.js";
import {
  FILL_PORT_NAME,
  type BackgroundToContentMessage,
  type ContentToBackgroundMessage,
} from "./protocol.js";

declare global {
  interface Window {
    __banyanContentInstalled?: boolean;
  }
}

function post(port: chrome.runtime.Port, msg: ContentToBackgroundMessage): void {
  port.postMessage(msg);
}

function attachPortHandler(port: chrome.runtime.Port): void {
  if (port.name !== FILL_PORT_NAME) return;

  const assembler = new MediaTransferAssembler();

  port.onMessage.addListener((raw: unknown) => {
    const msg = raw as BackgroundToContentMessage;
    if (!msg || typeof msg.type !== "string") return;

    try {
      switch (msg.type) {
        case "media-start": {
          assembler.start(msg.transferId, msg.meta);
          return;
        }
        case "media-chunk": {
          assembler.appendChunk(msg.transferId, msg.base64);
          post(port, { type: "media-ack", transferId: msg.transferId, seq: msg.seq });
          return;
        }
        case "media-end": {
          assembler.finish(msg.transferId);
          post(port, { type: "media-done", transferId: msg.transferId });
          return;
        }
        case "media-abort": {
          assembler.abort(msg.transferId);
          return;
        }
        case "fill-run": {
          const files = assembler.getFiles();
          void fill(document, msg.payload, msg.fields, files)
            .then((result) => {
              post(port, {
                type: "fill-result",
                filled: result.filled,
                unfilled: result.unfilled,
                notes: result.notes,
                visibilityState: document.visibilityState,
                tabUrl: window.location.href,
              });
            })
            .catch((err: unknown) => {
              const message = err instanceof Error ? err.message : String(err);
              post(port, { type: "fill-error", error: message });
            });
          return;
        }
      }
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : String(err);
      post(port, { type: "fill-error", error: message });
    }
  });
}

if (!window.__banyanContentInstalled) {
  window.__banyanContentInstalled = true;
  chrome.runtime.onConnect.addListener(attachPortHandler);
}

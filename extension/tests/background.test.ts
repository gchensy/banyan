import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ExtensionTaskOut } from "../src/api.js";
import type {
  BackgroundToContentMessage,
  ContentToBackgroundMessage,
  PopupRequest,
  PopupResponse,
} from "../src/protocol.js";

type Listener<T extends unknown[]> = (...args: T) => unknown;

function makeEvent<T extends unknown[]>() {
  const listeners = new Set<Listener<T>>();
  return {
    addListener(fn: Listener<T>) {
      listeners.add(fn);
    },
    removeListener(fn: Listener<T>) {
      listeners.delete(fn);
    },
    emit(...args: T) {
      return [...listeners].map((fn) => fn(...args));
    },
  };
}

interface MockPort {
  name: string;
  onMessage: ReturnType<typeof makeEvent<[unknown]>>;
  onDisconnect: ReturnType<typeof makeEvent<[]>>;
  postMessage: ReturnType<typeof vi.fn>;
  disconnect: ReturnType<typeof vi.fn>;
}

function createChromeMock() {
  const storageData: Record<string, unknown> = {};
  const sessionData: Record<string, unknown> = {};
  const alarms = new Map<string, { name: string; periodInMinutes?: number }>();
  const tabs = new Map<
    number,
    { id: number; url?: string; status: string; windowId: number; active: boolean }
  >();
  const notifications = new Map<string, unknown>();
  let nextTabId = 100;

  const onInstalled = makeEvent<[]>();
  const onStartup = makeEvent<[]>();
  const onMessage = makeEvent<[unknown, chrome.runtime.MessageSender, (res: unknown) => void]>();
  const onAlarm = makeEvent<[chrome.alarms.Alarm]>();
  const onPermissionsAdded = makeEvent<[chrome.permissions.Permissions]>();
  const onNotificationClicked = makeEvent<[string]>();
  const onTabUpdated = makeEvent<[number, chrome.tabs.OnUpdatedInfo, chrome.tabs.Tab]>();
  const onTabActivated = makeEvent<[{ tabId: number; windowId: number }]>();
  const onTabRemoved = makeEvent<[number]>();
  const onWindowFocusChanged = makeEvent<[number]>();

  const portHandlers: Array<(tabId: number, port: MockPort) => void> = [];

  const mock = {
    storageData,
    sessionData,
    alarms,
    tabs,
    notifications,
    onInstalled,
    onStartup,
    onMessage,
    onAlarm,
    onPermissionsAdded,
    onNotificationClicked,
    onTabUpdated,
    onTabActivated,
    onTabRemoved,
    onWindowFocusChanged,
    nextTabUrlOverride: undefined as string | null | undefined,
    onConnectPort(handler: (tabId: number, port: MockPort) => void) {
      portHandlers.push(handler);
    },
    grantedOrigins: new Set<string>(["http://127.0.0.1:8010/*"]),
    executeScriptCalls: [] as Array<{ target: { tabId: number }; files: string[] }>,
    chrome: {
      runtime: {
        id: "banyan-test-ext-id",
        getManifest: () => ({ version: "0.1.0" }),
        getURL: (p: string) => `chrome-extension://banyan-test-ext-id/${p}`,
        onInstalled,
        onStartup,
        onMessage,
      },
      i18n: {
        getMessage: (key: string, subs?: string | string[]) =>
          subs ? `${key}:${Array.isArray(subs) ? subs.join(",") : subs}` : key,
      },
      storage: {
        local: {
          async get(keys: string | string[]) {
            const list = Array.isArray(keys) ? keys : [keys];
            const out: Record<string, unknown> = {};
            for (const k of list) {
              if (k in storageData) out[k] = structuredClone(storageData[k]);
            }
            return out;
          },
          async set(items: Record<string, unknown>) {
            for (const [k, v] of Object.entries(items)) {
              storageData[k] = structuredClone(v);
            }
          },
          async remove(keys: string | string[]) {
            const list = Array.isArray(keys) ? keys : [keys];
            for (const k of list) delete storageData[k];
          },
        },
        session: {
          async get(keys: string | string[]) {
            const list = Array.isArray(keys) ? keys : [keys];
            const out: Record<string, unknown> = {};
            for (const k of list) {
              if (k in sessionData) out[k] = structuredClone(sessionData[k]);
            }
            return out;
          },
          async set(items: Record<string, unknown>) {
            for (const [k, v] of Object.entries(items)) {
              sessionData[k] = structuredClone(v);
            }
          },
          async remove(keys: string | string[]) {
            const list = Array.isArray(keys) ? keys : [keys];
            for (const k of list) delete sessionData[k];
          },
        },
      },
      alarms: {
        async create(name: string, info: { periodInMinutes?: number }) {
          alarms.set(name, { name, periodInMinutes: info.periodInMinutes });
        },
        async get(name: string) {
          return alarms.get(name);
        },
        async clear(name: string) {
          return alarms.delete(name);
        },
        onAlarm,
      },
      permissions: {
        async contains(opts: { origins?: string[] }) {
          return (opts.origins ?? []).every((o) => mock.grantedOrigins.has(o));
        },
        async remove(opts: { origins?: string[] }) {
          for (const o of opts.origins ?? []) mock.grantedOrigins.delete(o);
          return true;
        },
        onAdded: onPermissionsAdded,
      },
      notifications: {
        async create(id: string, opts: unknown) {
          notifications.set(id, opts);
          return id;
        },
        async clear(id: string) {
          return notifications.delete(id);
        },
        onClicked: onNotificationClicked,
      },
      tabs: {
        async create(opts: { url: string; active?: boolean }) {
          const id = nextTabId++;
          const resolvedUrl =
            mock.nextTabUrlOverride === null
              ? undefined
              : (mock.nextTabUrlOverride ?? opts.url);
          mock.nextTabUrlOverride = undefined;
          const tab = {
            id,
            url: resolvedUrl,
            status: "complete",
            windowId: 1,
            active: opts.active ?? true,
          };
          tabs.set(id, tab);
          return tab;
        },
        async get(id: number) {
          const tab = tabs.get(id);
          if (!tab) throw new Error(`No tab ${id}`);
          return tab;
        },
        async query(queryInfo: { active?: boolean; windowId?: number }) {
          return [...tabs.values()].filter(
            (t) =>
              (queryInfo.active === undefined || t.active === queryInfo.active) &&
              (queryInfo.windowId === undefined || t.windowId === queryInfo.windowId),
          );
        },
        async update(id: number, props: { active?: boolean }) {
          const tab = tabs.get(id);
          if (!tab) throw new Error(`No tab ${id}`);
          return { ...tab, ...props };
        },
        connect(tabId: number, info: { name: string }) {
          const port: MockPort = {
            name: info.name,
            onMessage: makeEvent<[unknown]>(),
            onDisconnect: makeEvent<[]>(),
            postMessage: vi.fn(),
            disconnect: vi.fn(),
          };
          for (const h of portHandlers) h(tabId, port);
          return port;
        },
        onUpdated: onTabUpdated,
        onActivated: onTabActivated,
        onRemoved: onTabRemoved,
      },
      windows: {
        WINDOW_ID_NONE: -1,
        onFocusChanged: onWindowFocusChanged,
        async update(_id: number, _info: unknown) {
          return {};
        },
      },
      scripting: {
        async executeScript(injection: { target: { tabId: number }; files: string[] }) {
          mock.executeScriptCalls.push(injection);
          return [];
        },
      },
    },
  };

  return mock;
}

function sendPopup(
  mock: ReturnType<typeof createChromeMock>,
  req: PopupRequest,
): Promise<PopupResponse> {
  return new Promise((resolve) => {
    mock.onMessage.emit(
      req,
      { id: mock.chrome.runtime.id } as chrome.runtime.MessageSender,
      (res) => resolve(res as PopupResponse),
    );
  });
}

function flushMicrotasks(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 50));
}

describe("background service worker", () => {
  const originalChrome = globalThis.chrome;
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    vi.resetModules();
  });

  afterEach(() => {
    globalThis.chrome = originalChrome;
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("pairs, registers 30s alarm, opens immediate task, injects content.js, streams media, reports filled & harvests published URL", async () => {
    const mock = createChromeMock();
    globalThis.chrome = mock.chrome as unknown as typeof chrome;

    const apiCalls: Array<{ method: string; url: string; body?: unknown }> = [];
    const mediaBytes = new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10]);

    const task: ExtensionTaskOut = {
      id: "task-x-1",
      target_id: "target-x-1",
      platform_code: "x",
      state: "claimed",
      scheduled: false,
      created_at: "2026-12-03T12:00:00Z",
      payload: {
        platform: "x",
        content_type: "dynamic",
        title: null,
        body: "Hello from Banyan #test",
        tags: [],
        media: [
          {
            material_id: "m1",
            role: "inline",
            position: 0,
            kind: "image",
            mime: "image/png",
            sha256: "abc",
            width: 100,
            height: 100,
          },
        ],
        publish_url: "https://x.com/compose/post",
        fields: ["body", "media"],
      },
    };

    let claimedOnce = false;
    globalThis.fetch = vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      const parsedBody = typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
      apiCalls.push({ method, url, body: parsedBody });

      if (url.endsWith("/api/v1/extension/pair")) {
        return new Response(
          JSON.stringify({ credential: "banyan_ext_tok1", channel: { id: "ch1", name: "Chrome" } }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/v1/extension/tasks")) {
        const list = claimedOnce ? [] : [task];
        claimedOnce = true;
        return new Response(JSON.stringify(list), { status: 200 });
      }
      if (url.endsWith("/api/v1/extension/tasks/task-x-1/media/0")) {
        return new Response(mediaBytes, { status: 200, headers: { "Content-Type": "image/png" } });
      }
      return new Response(JSON.stringify({ ...task, state: "filled" }), { status: 200 });
    });

    // Simulate content script port responding to chunked media transfer and fill-run.
    const receivedChunks: string[] = [];
    mock.onConnectPort((_tabId, port) => {
      port.postMessage.mockImplementation((msg: BackgroundToContentMessage) => {
        if (msg.type === "media-chunk") {
          receivedChunks.push(msg.base64);
          queueMicrotask(() => {
            port.onMessage.emit({
              type: "media-ack",
              transferId: msg.transferId,
              seq: msg.seq,
            } satisfies ContentToBackgroundMessage);
          });
        } else if (msg.type === "media-end") {
          queueMicrotask(() => {
            port.onMessage.emit({
              type: "media-done",
              transferId: msg.transferId,
            } satisfies ContentToBackgroundMessage);
          });
        } else if (msg.type === "fill-run") {
          queueMicrotask(() => {
            port.onMessage.emit({
              type: "fill-result",
              filled: ["body", "media"],
              unfilled: [],
              visibilityState: "visible",
              tabUrl: "https://x.com/compose/post",
            } satisfies ContentToBackgroundMessage);
          });
        }
      });
    });

    await import("../src/background.js");

    const pairRes = await sendPopup(mock, {
      type: "pair",
      serverUrl: "http://127.0.0.1:8010",
      code: "K7QM-2XPA",
    });
    expect(pairRes.ok).toBe(true);
    expect(mock.alarms.get("banyan-poll-tasks")?.periodInMinutes).toBe(0.5);

    await flushMicrotasks();

    // Verify content.js was injected ONLY into the created tab.
    expect(mock.executeScriptCalls).toEqual([{ target: { tabId: 100 }, files: ["content.js"] }]);
    expect(receivedChunks.length).toBe(1);

    // Verify filled was reported with unfilled: [] and tab_url.
    const filledCall = apiCalls.find((c) => c.url.endsWith("/task-x-1/filled"));
    expect(filledCall?.body).toEqual({ unfilled: [], tab_url: "https://x.com/compose/post" });

    // Simulate user clicking Post on X and platform redirecting to the permalink.
    mock.onTabUpdated.emit(
      100,
      { url: "https://x.com/alice/status/999888777" },
      { id: 100, url: "https://x.com/alice/status/999888777" } as chrome.tabs.Tab,
    );
    await flushMicrotasks();

    const publishedCall = apiCalls.find((c) => c.url.endsWith("/task-x-1/published"));
    expect(publishedCall?.body).toEqual({ post_url: "https://x.com/alice/status/999888777" });

    // Unpair revokes alarm, storage, and optional host permission.
    const unpairRes = await sendPopup(mock, { type: "unpair" });
    expect(unpairRes.ok).toBe(true);
    expect(mock.alarms.has("banyan-poll-tasks")).toBe(false);
    expect(mock.grantedOrigins.has("http://127.0.0.1:8010/*")).toBe(false);
  });

  it("notifies instead of opening tab for scheduled tasks, then opens on notification click", async () => {
    const mock = createChromeMock();
    globalThis.chrome = mock.chrome as unknown as typeof chrome;

    // Pre-seed paired config.
    mock.storageData["banyan_config"] = {
      serverUrl: "http://127.0.0.1:8010",
      originPattern: "http://127.0.0.1:8010/*",
      credential: "banyan_ext_tok2",
      channelId: "ch2",
      channelName: "Edge",
      pairedAt: "2026-12-03T11:00:00Z",
      tabOpenMode: "smart",
    };

    const scheduledTask: ExtensionTaskOut = {
      id: "task-xhs-1",
      target_id: "target-xhs-1",
      platform_code: "xiaohongshu",
      state: "claimed",
      scheduled: true,
      created_at: "2026-12-03T12:00:00Z",
      payload: {
        platform: "xiaohongshu",
        content_type: "dynamic",
        title: "定时发布笔记",
        body: "正文 #标签#",
        tags: [],
        media: [],
        publish_url: "https://creator.xiaohongshu.com/publish/publish",
        fields: [],
      },
    };

    const filledCalls: unknown[] = [];
    globalThis.fetch = vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/extension/tasks")) {
        return new Response(JSON.stringify([scheduledTask]), { status: 200 });
      }
      if (url.endsWith("/filled")) {
        filledCalls.push(JSON.parse(String(init?.body)));
        return new Response(JSON.stringify({ ...scheduledTask, state: "filled" }), { status: 200 });
      }
      return new Response("{}", { status: 200 });
    });

    const { pollTasks } = await import("../src/background.js");
    await pollTasks();

    // Must NOT open a tab automatically for scheduled task; must create a notification.
    expect(mock.tabs.size).toBe(0);
    expect(mock.notifications.has("banyan-task:task-xhs-1")).toBe(true);

    // Clicking the notification opens the Xiaohongshu publish page and reports filled (no script injection since fields=[]).
    mock.onNotificationClicked.emit("banyan-task:task-xhs-1");
    await flushMicrotasks();

    expect(mock.tabs.size).toBe(1);
    expect(mock.executeScriptCalls).toHaveLength(0);
    expect(filledCalls).toEqual([
      { unfilled: [], tab_url: "https://creator.xiaohongshu.com/publish/publish" },
    ]);
  });

  it("defers hidden-tab unfilled fields and retries once the user activates the tab", async () => {
    const mock = createChromeMock();
    globalThis.chrome = mock.chrome as unknown as typeof chrome;

    mock.storageData["banyan_config"] = {
      serverUrl: "http://127.0.0.1:8010",
      originPattern: "http://127.0.0.1:8010/*",
      credential: "banyan_ext_tok3",
      channelId: "ch3",
      channelName: "Chrome",
      pairedAt: "2026-12-03T11:00:00Z",
      tabOpenMode: "smart",
    };

    const task: ExtensionTaskOut = {
      id: "task-bili-1",
      target_id: "target-bili-1",
      platform_code: "bilibili",
      state: "claimed",
      scheduled: false,
      created_at: "2026-12-03T12:00:00Z",
      payload: {
        platform: "bilibili",
        content_type: "dynamic",
        title: null,
        body: "隐藏标签页重试测试",
        tags: [],
        media: [],
        publish_url: "https://t.bilibili.com/",
        fields: ["body"],
      },
    };

    const filledBodies: unknown[] = [];
    globalThis.fetch = vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/extension/tasks")) {
        return new Response(JSON.stringify([task]), { status: 200 });
      }
      if (url.endsWith("/filled")) {
        filledBodies.push(JSON.parse(String(init?.body)));
        return new Response(JSON.stringify({ ...task, state: "filled" }), { status: 200 });
      }
      return new Response("{}", { status: 200 });
    });

    let attempt = 0;
    mock.onConnectPort((_tabId, port) => {
      port.postMessage.mockImplementation((msg: BackgroundToContentMessage) => {
        if (msg.type === "fill-run") {
          attempt += 1;
          queueMicrotask(() => {
            if (attempt === 1) {
              // First attempt while tab is hidden: composer hasn't mounted yet.
              port.onMessage.emit({
                type: "fill-result",
                filled: [],
                unfilled: ["body"],
                visibilityState: "hidden",
                tabUrl: "https://t.bilibili.com/",
              } satisfies ContentToBackgroundMessage);
            } else {
              // Second attempt after user activates tab: succeeds!
              port.onMessage.emit({
                type: "fill-result",
                filled: ["body"],
                unfilled: [],
                visibilityState: "visible",
                tabUrl: "https://t.bilibili.com/",
              } satisfies ContentToBackgroundMessage);
            }
          });
        }
      });
    });

    const { pollTasks } = await import("../src/background.js");
    await pollTasks();
    await flushMicrotasks();

    // Still waiting for user focus — has NOT prematurely reported unfilled.
    expect(attempt).toBe(1);
    expect(filledBodies).toHaveLength(0);

    // User switches to tab 100 -> extension retries and succeeds.
    mock.onTabActivated.emit({ tabId: 100, windowId: 1 });
    await flushMicrotasks();

    expect(attempt).toBe(2);
    expect(filledBodies).toEqual([{ unfilled: [], tab_url: "https://t.bilibili.com/" }]);
  });

  it("rejects PopupRequest messages originating from content scripts in web tabs", async () => {
    const mock = createChromeMock();
    globalThis.chrome = mock.chrome as unknown as typeof chrome;

    await import("../src/background.js");

    const spy = vi.fn();
    const returned = mock.onMessage.emit(
      { type: "get_state" },
      { id: mock.chrome.runtime.id, tab: { id: 42 } } as chrome.runtime.MessageSender,
      spy,
    );
    expect(returned).toEqual([false]);
    expect(spy).not.toHaveBeenCalled();
  });

  it("does not block subsequent 30s heartbeat polls while a slow fill is in flight", async () => {
    const mock = createChromeMock();
    globalThis.chrome = mock.chrome as unknown as typeof chrome;

    mock.storageData["banyan_config"] = {
      serverUrl: "http://127.0.0.1:8010",
      originPattern: "http://127.0.0.1:8010/*",
      credential: "banyan_ext_hb",
      channelId: "ch-hb",
      channelName: "Chrome",
      pairedAt: "2026-12-03T11:00:00Z",
      tabOpenMode: "smart",
    };

    const task: ExtensionTaskOut = {
      id: "task-slow-1",
      target_id: "target-slow-1",
      platform_code: "x",
      state: "claimed",
      scheduled: false,
      created_at: "2026-12-03T12:00:00Z",
      payload: {
        platform: "x",
        content_type: "dynamic",
        title: null,
        body: "Slow fill",
        tags: [],
        media: [],
        publish_url: "https://x.com/compose/post",
        fields: ["body"],
      },
    };

    let claimCount = 0;
    globalThis.fetch = vi.fn<typeof fetch>().mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/extension/tasks")) {
        claimCount += 1;
        return new Response(JSON.stringify([task]), { status: 200 });
      }
      return new Response(JSON.stringify({ ...task, state: "filled" }), { status: 200 });
    });

    // Hold the content script response open until manually released.
    let releaseFill: (() => void) | null = null;
    mock.onConnectPort((_tabId, port) => {
      port.postMessage.mockImplementation((msg: BackgroundToContentMessage) => {
        if (msg.type === "fill-run") {
          releaseFill = () => {
            port.onMessage.emit({
              type: "fill-result",
              filled: ["body"],
              unfilled: [],
              visibilityState: "visible",
              tabUrl: "https://x.com/compose/post",
            } satisfies ContentToBackgroundMessage);
          };
        }
      });
    });

    const { pollTasks } = await import("../src/background.js");
    await pollTasks();
    await flushMicrotasks();

    // First fill is still pending; a second poll must run immediately as a heartbeat without opening a duplicate tab.
    expect(releaseFill).not.toBeNull();
    await pollTasks();
    expect(claimCount).toBe(2);
    expect(mock.tabs.size).toBe(1);

    releaseFill!();
    await flushMicrotasks();
  });

  it("reports clear login failure when a cross-host redirect hides loadedTab.url", async () => {
    const mock = createChromeMock();
    globalThis.chrome = mock.chrome as unknown as typeof chrome;
    // Simulate Chromium omitting tab.url when member.bilibili.com redirects to passport.bilibili.com.
    mock.nextTabUrlOverride = null;

    mock.storageData["banyan_config"] = {
      serverUrl: "http://127.0.0.1:8010",
      originPattern: "http://127.0.0.1:8010/*",
      credential: "banyan_ext_login",
      channelId: "ch-login",
      channelName: "Chrome",
      pairedAt: "2026-12-03T11:00:00Z",
      tabOpenMode: "smart",
    };

    const task: ExtensionTaskOut = {
      id: "task-login-1",
      target_id: "target-login-1",
      platform_code: "bilibili",
      state: "claimed",
      scheduled: false,
      created_at: "2026-12-03T12:00:00Z",
      payload: {
        platform: "bilibili",
        content_type: "dynamic",
        title: null,
        body: "Needs login",
        tags: [],
        media: [],
        publish_url: "https://t.bilibili.com/",
        fields: ["body"],
      },
    };

    const failedPayloads: unknown[] = [];
    globalThis.fetch = vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/extension/tasks")) {
        return new Response(JSON.stringify([task]), { status: 200 });
      }
      if (url.endsWith("/failed")) {
        failedPayloads.push(JSON.parse(String(init?.body)));
        return new Response(JSON.stringify({ ...task, state: "failed" }), { status: 200 });
      }
      return new Response("{}", { status: 200 });
    });

    const { pollTasks } = await import("../src/background.js");
    await pollTasks();
    await flushMicrotasks();

    expect(mock.executeScriptCalls).toHaveLength(0);
    expect(failedPayloads).toEqual([
      { error: "Platform redirected to login page; sign in and retry" },
    ]);
  });

  it("retries waiting_for_focus when the browser window regains focus (windows.onFocusChanged)", async () => {
    const mock = createChromeMock();
    globalThis.chrome = mock.chrome as unknown as typeof chrome;

    mock.storageData["banyan_config"] = {
      serverUrl: "http://127.0.0.1:8010",
      originPattern: "http://127.0.0.1:8010/*",
      credential: "banyan_ext_win",
      channelId: "ch-win",
      channelName: "Chrome",
      pairedAt: "2026-12-03T11:00:00Z",
      tabOpenMode: "smart",
    };

    const task: ExtensionTaskOut = {
      id: "task-win-1",
      target_id: "target-win-1",
      platform_code: "x",
      state: "claimed",
      scheduled: false,
      created_at: "2026-12-03T12:00:00Z",
      payload: {
        platform: "x",
        content_type: "dynamic",
        title: null,
        body: "Window refocus retry",
        tags: [],
        media: [],
        publish_url: "https://x.com/compose/post",
        fields: ["body"],
      },
    };

    const filledBodies: unknown[] = [];
    globalThis.fetch = vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/extension/tasks")) {
        return new Response(JSON.stringify([task]), { status: 200 });
      }
      if (url.endsWith("/filled")) {
        filledBodies.push(JSON.parse(String(init?.body)));
        return new Response(JSON.stringify({ ...task, state: "filled" }), { status: 200 });
      }
      return new Response("{}", { status: 200 });
    });

    let attempt = 0;
    mock.onConnectPort((_tabId, port) => {
      port.postMessage.mockImplementation((msg: BackgroundToContentMessage) => {
        if (msg.type === "fill-run") {
          attempt += 1;
          queueMicrotask(() => {
            port.onMessage.emit({
              type: "fill-result",
              filled: attempt === 1 ? [] : ["body"],
              unfilled: attempt === 1 ? ["body"] : [],
              visibilityState: attempt === 1 ? "hidden" : "visible",
              tabUrl: "https://x.com/compose/post",
            } satisfies ContentToBackgroundMessage);
          });
        }
      });
    });

    const { pollTasks } = await import("../src/background.js");
    await pollTasks();
    await flushMicrotasks();
    expect(attempt).toBe(1);
    expect(filledBodies).toHaveLength(0);

    // Refocusing window 1 retries active tab 100 without requiring tabs.onActivated.
    mock.onWindowFocusChanged.emit(1);
    await flushMicrotasks();
    expect(attempt).toBe(2);
    expect(filledBodies).toEqual([{ unfilled: [], tab_url: "https://x.com/compose/post" }]);
  });

  it("resumes an interrupted opening/filling task on its existing tab after a service worker restart", async () => {
    const mock = createChromeMock();
    globalThis.chrome = mock.chrome as unknown as typeof chrome;

    mock.storageData["banyan_config"] = {
      serverUrl: "http://127.0.0.1:8010",
      originPattern: "http://127.0.0.1:8010/*",
      credential: "banyan_ext_resume",
      channelId: "ch-resume",
      channelName: "Chrome",
      pairedAt: "2026-12-03T11:00:00Z",
      tabOpenMode: "smart",
    };

    // Simulate an open tab left behind when the previous service worker terminated mid-fill.
    mock.tabs.set(77, {
      id: 77,
      url: "https://t.bilibili.com/",
      status: "complete",
      windowId: 1,
      active: true,
    });
    mock.storageData["banyan_recent_tasks"] = [
      {
        taskId: "task-resume-1",
        targetId: "target-resume-1",
        platform: "bilibili",
        contentType: "dynamic",
        title: "",
        publishUrl: "https://t.bilibili.com/",
        state: "filling",
        tabId: 77,
        unfilled: [],
        postUrl: null,
        error: null,
        createdAt: "2026-12-03T12:00:00Z",
        updatedAt: "2026-12-03T12:00:10Z",
      },
    ];

    const task: ExtensionTaskOut = {
      id: "task-resume-1",
      target_id: "target-resume-1",
      platform_code: "bilibili",
      state: "claimed",
      scheduled: false,
      created_at: "2026-12-03T12:00:00Z",
      payload: {
        platform: "bilibili",
        content_type: "dynamic",
        title: null,
        body: "Recovered after SW restart",
        tags: [],
        media: [],
        publish_url: "https://t.bilibili.com/",
        fields: ["body"],
      },
    };

    const filledBodies: unknown[] = [];
    globalThis.fetch = vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/extension/tasks")) {
        return new Response(JSON.stringify([task]), { status: 200 });
      }
      if (url.endsWith("/filled")) {
        filledBodies.push(JSON.parse(String(init?.body)));
        return new Response(JSON.stringify({ ...task, state: "filled" }), { status: 200 });
      }
      return new Response("{}", { status: 200 });
    });

    mock.onConnectPort((_tabId, port) => {
      port.postMessage.mockImplementation((msg: BackgroundToContentMessage) => {
        if (msg.type === "fill-run") {
          queueMicrotask(() => {
            port.onMessage.emit({
              type: "fill-result",
              filled: ["body"],
              unfilled: [],
              visibilityState: "visible",
              tabUrl: "https://t.bilibili.com/",
            } satisfies ContentToBackgroundMessage);
          });
        }
      });
    });

    const { pollTasks } = await import("../src/background.js");
    await pollTasks();
    await flushMicrotasks();

    // Reused tab 77 without creating a duplicate tab, injected content.js, and reported filled.
    expect(mock.tabs.size).toBe(1);
    expect(mock.executeScriptCalls).toEqual([{ target: { tabId: 77 }, files: ["content.js"] }]);
    expect(filledBodies).toEqual([{ unfilled: [], tab_url: "https://t.bilibili.com/" }]);
  });

  it("auto-completes first-time pairing via permissions.onAdded when Chrome closes the popup", async () => {
    const mock = createChromeMock();
    mock.grantedOrigins.clear();
    globalThis.chrome = mock.chrome as unknown as typeof chrome;

    const pairCalls: string[] = [];
    globalThis.fetch = vi.fn<typeof fetch>().mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/extension/pair")) {
        pairCalls.push(url);
        return new Response(
          JSON.stringify({
            channel: { id: "ch-auto", name: "Auto Paired Chrome", kind: "extension" },
            credential: "banyan_ext_auto_secret",
          }),
          { status: 200 },
        );
      }
      return new Response("[]", { status: 200 });
    });

    await import("../src/background.js");
    const { savePendingPair } = await import("../src/storage.js");

    // Popup stages pending pairing intent in session storage just before requesting host permission.
    await savePendingPair({
      serverUrl: "http://127.0.0.1:8010",
      originPattern: "http://127.0.0.1:8010/*",
      code: "ABCD-EFGH",
      createdAt: Date.now(),
    });

    // User clicks Allow on Chrome's native dialog (popup is already closed).
    mock.grantedOrigins.add("http://127.0.0.1:8010/*");
    mock.onPermissionsAdded.emit({ origins: ["http://127.0.0.1:8010/*"] });
    await flushMicrotasks();

    expect(pairCalls).toHaveLength(1);
    expect(mock.sessionData["banyan_pending_pair"]).toBeUndefined();
    expect(mock.alarms.has("banyan-poll-tasks")).toBe(true);

    const stateRes = await sendPopup(mock, { type: "get_state" });
    expect(stateRes.ok).toBe(true);
    if (stateRes.ok) {
      expect(stateRes.state.config?.channelName).toBe("Auto Paired Chrome");
      expect(stateRes.state.status.state).toBe("connected");
      expect(stateRes.state.lastPairError).toBeNull();
    }
  });

  it("deduplicates concurrent permissions.onAdded and popup pair messages so the one-time code is sent once", async () => {
    const mock = createChromeMock();
    mock.grantedOrigins.clear();
    globalThis.chrome = mock.chrome as unknown as typeof chrome;

    let pairRequests = 0;
    globalThis.fetch = vi.fn<typeof fetch>().mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/extension/pair")) {
        pairRequests += 1;
        return new Response(
          JSON.stringify({
            channel: { id: "ch-dedup", name: "Dedup Chrome", kind: "extension" },
            credential: "banyan_ext_dedup_secret",
          }),
          { status: 200 },
        );
      }
      return new Response("[]", { status: 200 });
    });

    await import("../src/background.js");
    const { savePendingPair } = await import("../src/storage.js");

    await savePendingPair({
      serverUrl: "http://127.0.0.1:8010",
      originPattern: "http://127.0.0.1:8010/*",
      code: "WXYZ-1234",
      createdAt: Date.now(),
    });

    // Simulate a browser that BOTH fires permissions.onAdded AND keeps the popup alive to send `pair`.
    mock.grantedOrigins.add("http://127.0.0.1:8010/*");
    mock.onPermissionsAdded.emit({ origins: ["http://127.0.0.1:8010/*"] });
    const popupRes = await sendPopup(mock, {
      type: "pair",
      serverUrl: "http://127.0.0.1:8010",
      code: "wxyz-1234",
    });
    await flushMicrotasks();

    expect(pairRequests).toBe(1);
    expect(popupRes.ok).toBe(true);
    if (popupRes.ok) {
      expect(popupRes.state.config?.channelName).toBe("Dedup Chrome");
    }
  });

  it("surfaces a one-shot error on next popup open if background auto-pair fails, and ignores expired intents", async () => {
    const mock = createChromeMock();
    mock.grantedOrigins.clear();
    globalThis.chrome = mock.chrome as unknown as typeof chrome;

    globalThis.fetch = vi.fn<typeof fetch>().mockImplementation(async (input) => {
      if (String(input).endsWith("/api/v1/extension/pair")) {
        return new Response(
          JSON.stringify({ error: { code: "INVALID_PAIRING_CODE", message: "Wrong code" } }),
          { status: 400 },
        );
      }
      return new Response("[]", { status: 200 });
    });

    await import("../src/background.js");
    const { PENDING_PAIR_TTL_MS, savePendingPair } = await import("../src/storage.js");

    // 1) Expired pending pair is ignored on permissions.onAdded.
    await savePendingPair({
      serverUrl: "http://127.0.0.1:8010",
      originPattern: "http://127.0.0.1:8010/*",
      code: "OLD1-OLD2",
      createdAt: Date.now() - PENDING_PAIR_TTL_MS - 1_000,
    });
    mock.grantedOrigins.add("http://127.0.0.1:8010/*");
    mock.onPermissionsAdded.emit({ origins: ["http://127.0.0.1:8010/*"] });
    await flushMicrotasks();
    expect(globalThis.fetch).not.toHaveBeenCalled();

    // 2) Fresh pending pair that fails with INVALID_PAIRING_CODE surfaces once via get_state.
    await savePendingPair({
      serverUrl: "http://127.0.0.1:8010",
      originPattern: "http://127.0.0.1:8010/*",
      code: "BAD1-BAD2",
      createdAt: Date.now(),
    });
    mock.onPermissionsAdded.emit({ origins: ["http://127.0.0.1:8010/*"] });
    await flushMicrotasks();

    const firstOpen = await sendPopup(mock, { type: "get_state" });
    expect(firstOpen.ok).toBe(true);
    if (firstOpen.ok) {
      expect(firstOpen.state.config).toBeNull();
      expect(firstOpen.state.lastPairError?.code).toBe("INVALID_PAIRING_CODE");
      expect(firstOpen.state.lastPairError?.serverUrl).toBe("http://127.0.0.1:8010");
    }

    // Consumed after showing once so subsequent popup opens start clean.
    const secondOpen = await sendPopup(mock, { type: "get_state" });
    expect(secondOpen.ok).toBe(true);
    if (secondOpen.ok) {
      expect(secondOpen.state.lastPairError).toBeNull();
    }
  });
});

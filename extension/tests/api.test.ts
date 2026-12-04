import { describe, expect, it, vi } from "vitest";

import {
  claimTasks,
  fetchTaskMedia,
  normalizeServerUrl,
  pairExtension,
  reportTaskFailed,
  reportTaskFilled,
  reportTaskPublished,
  type BanyanApiError,
} from "../src/api.js";

describe("normalizeServerUrl", () => {
  it("normalizes valid http and https URLs and builds Chrome origin patterns", () => {
    expect(normalizeServerUrl("http://127.0.0.1:8010/")).toEqual({
      baseUrl: "http://127.0.0.1:8010",
      origin: "http://127.0.0.1:8010",
      originPattern: "http://127.0.0.1:8010/*",
    });

    expect(normalizeServerUrl("https://banyan.example.com/sub/")).toEqual({
      baseUrl: "https://banyan.example.com/sub",
      origin: "https://banyan.example.com",
      originPattern: "https://banyan.example.com/*",
    });

    expect(normalizeServerUrl("127.0.0.1:8010")).toEqual({
      baseUrl: "http://127.0.0.1:8010",
      origin: "http://127.0.0.1:8010",
      originPattern: "http://127.0.0.1:8010/*",
    });

    expect(normalizeServerUrl("localhost:8010/app/")).toEqual({
      baseUrl: "http://localhost:8010/app",
      origin: "http://localhost:8010",
      originPattern: "http://localhost:8010/*",
    });
  });

  it("rejects empty, non-http, or credential-bearing URLs", () => {
    expect(() => normalizeServerUrl("")).toThrow();
    expect(() => normalizeServerUrl("ftp://example.com")).toThrow();
    expect(() => normalizeServerUrl("file:///etc/passwd")).toThrow();
    expect(() => normalizeServerUrl("javascript:alert(1)")).toThrow();
    expect(() => normalizeServerUrl("http://user:pass@127.0.0.1:8010")).toThrow();
  });
});

describe("Banyan extension API client", () => {
  it("calls POST /api/v1/extension/pair with credentials omitted and returns PairedOut", async () => {
    const mockFetch = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({
          credential: "banyan_ext_secret",
          channel: { id: "ch-1", name: "My Chrome" },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    const out = await pairExtension("http://127.0.0.1:8010", " k7qm-2xpa ", "0.1.0", mockFetch);
    expect(out.credential).toBe("banyan_ext_secret");
    expect(out.channel.name).toBe("My Chrome");

    const [url, init] = mockFetch.mock.calls[0]!;
    expect(url).toBe("http://127.0.0.1:8010/api/v1/extension/pair");
    expect(init?.method).toBe("POST");
    expect(init?.credentials).toBe("omit");
    expect(JSON.parse(String(init?.body))).toEqual({ code: "K7QM-2XPA", version: "0.1.0" });
  });

  it("parses structured backend error responses into BanyanApiError", async () => {
    const mockFetch = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({
          error: {
            code: "TOO_MANY_ATTEMPTS",
            message: "Too many wrong pairing codes; try again later",
            details: { retry_after: 120 },
          },
        }),
        { status: 429, headers: { "Content-Type": "application/json" } },
      ),
    );

    await expect(
      pairExtension("http://127.0.0.1:8010", "AAAA-AAAA", "0.1.0", mockFetch),
    ).rejects.toMatchObject({
      name: "BanyanApiError",
      status: 429,
      code: "TOO_MANY_ATTEMPTS",
      details: { retry_after: 120 },
    } satisfies Partial<BanyanApiError>);
  });

  it("sends Bearer auth on claim, media, filled, failed, and published endpoints", async () => {
    const mockFetch = vi.fn<typeof fetch>().mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/tasks")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url.includes("/media/")) {
        return new Response(new Uint8Array([1, 2, 3]), {
          status: 200,
          headers: { "Content-Type": "image/png" },
        });
      }
      return new Response(JSON.stringify({ id: "t-1", state: "filled" }), { status: 200 });
    });

    await claimTasks("http://127.0.0.1:8010", "banyan_ext_tok", mockFetch);
    await fetchTaskMedia("http://127.0.0.1:8010", "banyan_ext_tok", "t-1", 0, mockFetch);
    await reportTaskFilled(
      "http://127.0.0.1:8010",
      "banyan_ext_tok",
      "t-1",
      { unfilled: ["tags"], tab_url: "https://x.com/compose/post" },
      mockFetch,
    );
    await reportTaskFailed("http://127.0.0.1:8010", "banyan_ext_tok", "t-1", "editor missing", mockFetch);
    await reportTaskPublished(
      "http://127.0.0.1:8010",
      "banyan_ext_tok",
      "t-1",
      "https://x.com/ana/status/1",
      mockFetch,
    );

    expect(mockFetch).toHaveBeenCalledTimes(5);
    const urls = mockFetch.mock.calls.map((c) => c[0]);
    expect(urls).toEqual([
      "http://127.0.0.1:8010/api/v1/extension/tasks",
      "http://127.0.0.1:8010/api/v1/extension/tasks/t-1/media/0",
      "http://127.0.0.1:8010/api/v1/extension/tasks/t-1/filled",
      "http://127.0.0.1:8010/api/v1/extension/tasks/t-1/failed",
      "http://127.0.0.1:8010/api/v1/extension/tasks/t-1/published",
    ]);

    for (const [, init] of mockFetch.mock.calls) {
      expect(init?.credentials).toBe("omit");
      expect((init?.headers as Record<string, string>).Authorization).toBe("Bearer banyan_ext_tok");
    }

    expect(JSON.parse(String(mockFetch.mock.calls[2]![1]?.body))).toEqual({
      unfilled: ["tags"],
      tab_url: "https://x.com/compose/post",
    });
    expect(JSON.parse(String(mockFetch.mock.calls[3]![1]?.body))).toEqual({
      error: "editor missing",
    });
    expect(JSON.parse(String(mockFetch.mock.calls[4]![1]?.body))).toEqual({
      post_url: "https://x.com/ana/status/1",
    });
  });
});

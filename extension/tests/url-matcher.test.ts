import { describe, expect, it } from "vitest";

import {
  isAllowedPublishUrl,
  isLikelyLoginUrl,
  matchPublishedPostUrl,
} from "../src/url-matcher.js";

describe("isAllowedPublishUrl", () => {
  it("accepts only https URLs on supported publish hosts", () => {
    expect(isAllowedPublishUrl("https://x.com/compose/post")).toBe(true);
    expect(isAllowedPublishUrl("https://member.bilibili.com/platform/upload/video/frame")).toBe(true);
    expect(isAllowedPublishUrl("https://member.bilibili.com/platform/upload/text/edit")).toBe(true);
    expect(isAllowedPublishUrl("https://t.bilibili.com/")).toBe(true);
    expect(isAllowedPublishUrl("https://creator.xiaohongshu.com/publish/publish")).toBe(true);
    expect(isAllowedPublishUrl("https://zhuanlan.zhihu.com/write")).toBe(true);

    expect(isAllowedPublishUrl("http://x.com/compose/post")).toBe(false);
    expect(isAllowedPublishUrl("javascript:alert(1)")).toBe(false);
    expect(isAllowedPublishUrl("chrome://extensions")).toBe(false);
    expect(isAllowedPublishUrl("https://evil.example/compose")).toBe(false);
  });
});

describe("isLikelyLoginUrl", () => {
  it("detects platform sign-in redirects without flagging publish pages", () => {
    expect(isLikelyLoginUrl("https://www.zhihu.com/signin?next=/write")).toBe(true);
    expect(isLikelyLoginUrl("https://x.com/i/flow/login")).toBe(true);
    expect(isLikelyLoginUrl("https://passport.bilibili.com/login")).toBe(true);
    expect(isLikelyLoginUrl("https://creator.xiaohongshu.com/login")).toBe(true);

    expect(isLikelyLoginUrl("https://x.com/compose/post")).toBe(false);
    expect(isLikelyLoginUrl("https://t.bilibili.com/")).toBe(false);
    expect(isLikelyLoginUrl("https://zhuanlan.zhihu.com/write")).toBe(false);
  });
});

describe("matchPublishedPostUrl", () => {
  it("captures unambiguous post permalinks", () => {
    expect(
      matchPublishedPostUrl("x", "dynamic", "https://x.com/alice_dev/status/1899999999999999?s=20"),
    ).toBe("https://x.com/alice_dev/status/1899999999999999");

    expect(
      matchPublishedPostUrl("bilibili", "video", "https://www.bilibili.com/video/BV1xx411c7mD/?vd_source=abc"),
    ).toBe("https://www.bilibili.com/video/BV1xx411c7mD");

    expect(
      matchPublishedPostUrl("bilibili", "article", "https://www.bilibili.com/read/cv12345678"),
    ).toBe("https://www.bilibili.com/read/cv12345678");

    expect(
      matchPublishedPostUrl("bilibili", "dynamic", "https://t.bilibili.com/987654321098765432"),
    ).toBe("https://t.bilibili.com/987654321098765432");

    expect(
      matchPublishedPostUrl("bilibili", "dynamic", "https://www.bilibili.com/opus/987654321098765432"),
    ).toBe("https://www.bilibili.com/opus/987654321098765432");

    expect(
      matchPublishedPostUrl("zhihu", "article", "https://zhuanlan.zhihu.com/p/123456789"),
    ).toBe("https://zhuanlan.zhihu.com/p/123456789");

    expect(
      matchPublishedPostUrl(
        "xiaohongshu",
        "dynamic",
        "https://www.xiaohongshu.com/explore/65a1b2c3d4e5f60718293a4b",
      ),
    ).toBe("https://www.xiaohongshu.com/explore/65a1b2c3d4e5f60718293a4b");
  });

  it("never produces false positives on compose, draft, feed, or login URLs", () => {
    expect(matchPublishedPostUrl("x", "dynamic", "https://x.com/compose/post")).toBeNull();
    expect(matchPublishedPostUrl("x", "dynamic", "https://x.com/home")).toBeNull();
    expect(matchPublishedPostUrl("x", "dynamic", "https://x.com/i/status/12345")).toBeNull();
    expect(matchPublishedPostUrl("x", "dynamic", "https://x.com/i/flow/login")).toBeNull();

    expect(matchPublishedPostUrl("zhihu", "article", "https://zhuanlan.zhihu.com/write")).toBeNull();
    // Zhihu draft URLs end with /edit — must NOT be treated as published!
    expect(matchPublishedPostUrl("zhihu", "article", "https://zhuanlan.zhihu.com/p/123456789/edit")).toBeNull();

    expect(matchPublishedPostUrl("bilibili", "dynamic", "https://t.bilibili.com/")).toBeNull();
    expect(
      matchPublishedPostUrl("bilibili", "video", "https://member.bilibili.com/platform/upload/video/frame"),
    ).toBeNull();
    expect(
      matchPublishedPostUrl("xiaohongshu", "dynamic", "https://creator.xiaohongshu.com/publish/publish"),
    ).toBeNull();
  });
});

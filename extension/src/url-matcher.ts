/**
 * URL validation and conservative published-post URL harvesting (docs/05 §5.2).
 *
 * Harvesting MUST have zero false positives: falsely reporting a feed, compose,
 * draft, or login page would mark an unpublished target as `success` in Banyan.
 *
 * Note on host permission scope: because `manifest.json` intentionally omits the
 * broad `"tabs"` permission and limits `host_permissions` to the 5 publish hosts,
 * `chrome.tabs.onUpdated` only observes URLs on those 5 hosts (`x.com`,
 * `t.bilibili.com`, `zhuanlan.zhihu.com`, `member.bilibili.com`,
 * `creator.xiaohongshu.com`). Off-host post redirects (e.g. `www.bilibili.com`,
 * `www.xiaohongshu.com`) therefore fall back to manual link backfill in Banyan's
 * Publish Center as designed in docs/05 §5.2; their patterns stay here for
 * completeness and direct unit testing.
 */

export const PUBLISH_HOSTS = new Set([
  "creator.xiaohongshu.com",
  "x.com",
  "t.bilibili.com",
  "member.bilibili.com",
  "zhuanlan.zhihu.com",
]);

/**
 * Verifies that a task's `publish_url` is an https URL on one of the supported
 * publish hosts declared in manifest `host_permissions`.
 */
export function isAllowedPublishUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    return parsed.protocol === "https:" && PUBLISH_HOSTS.has(parsed.hostname);
  } catch {
    return false;
  }
}

/**
 * Detects whether a publish tab was redirected to a platform login/sign-in page.
 */
export function isLikelyLoginUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    const host = parsed.hostname.toLowerCase();
    const path = parsed.pathname.toLowerCase();
    if (host === "passport.bilibili.com") return true;
    if ((host === "x.com" || host === "twitter.com") && path.startsWith("/i/flow/login")) {
      return true;
    }
    if ((host === "x.com" || host === "twitter.com") && path === "/login") {
      return true;
    }
    if (host.endsWith("zhihu.com") && (path.startsWith("/signin") || path.startsWith("/login"))) {
      return true;
    }
    if (host.endsWith("xiaohongshu.com") && path.startsWith("/login")) {
      return true;
    }
    return false;
  } catch {
    return false;
  }
}

const X_NON_USER_SEGMENTS = new Set([
  "i",
  "home",
  "compose",
  "intent",
  "search",
  "explore",
  "notifications",
  "messages",
  "settings",
  "login",
]);

/**
 * Returns a canonical published post permalink if `currentUrl` is unmistakably
 * a published post for `(platform, contentType)`, or `null` otherwise.
 */
export function matchPublishedPostUrl(
  platform: string,
  contentType: string,
  currentUrl: string,
  publishUrl?: string,
): string | null {
  if (!currentUrl) return null;
  let parsed: URL;
  try {
    parsed = new URL(currentUrl);
  } catch {
    return null;
  }
  if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
    return null;
  }

  // Never match the publish page itself or a login redirect.
  if (isLikelyLoginUrl(currentUrl)) return null;
  if (publishUrl) {
    try {
      const pub = new URL(publishUrl);
      if (pub.origin === parsed.origin && pub.pathname === parsed.pathname) {
        return null;
      }
    } catch {
      // Ignore malformed publishUrl.
    }
  }

  const host = parsed.hostname.toLowerCase();
  const path = parsed.pathname;

  switch (platform.toLowerCase()) {
    case "x": {
      if (host !== "x.com" && host !== "twitter.com") return null;
      const match = /^\/([A-Za-z0-9_]{1,30})\/status\/(\d+)\/?$/.exec(path);
      if (!match) return null;
      const [, handle, statusId] = match;
      if (!handle || !statusId || X_NON_USER_SEGMENTS.has(handle.toLowerCase())) {
        return null;
      }
      return `https://x.com/${handle}/status/${statusId}`;
    }

    case "bilibili": {
      if (contentType === "video") {
        if (host !== "www.bilibili.com") return null;
        const match = /^\/video\/(BV[0-9A-Za-z]{10,}|av\d+)\/?$/.exec(path);
        return match?.[1] ? `https://www.bilibili.com/video/${match[1]}` : null;
      }
      if (contentType === "article") {
        if (host !== "www.bilibili.com") return null;
        const readMatch = /^\/read\/(cv\d+)\/?$/.exec(path);
        if (readMatch?.[1]) return `https://www.bilibili.com/read/${readMatch[1]}`;
        const opusMatch = /^\/opus\/(\d+)\/?$/.exec(path);
        if (opusMatch?.[1]) return `https://www.bilibili.com/opus/${opusMatch[1]}`;
        return null;
      }
      if (contentType === "dynamic") {
        if (host === "t.bilibili.com") {
          const match = /^\/(\d{6,})\/?$/.exec(path);
          return match?.[1] ? `https://t.bilibili.com/${match[1]}` : null;
        }
        if (host === "www.bilibili.com") {
          const opusMatch = /^\/opus\/(\d+)\/?$/.exec(path);
          return opusMatch?.[1] ? `https://www.bilibili.com/opus/${opusMatch[1]}` : null;
        }
        return null;
      }
      return null;
    }

    case "zhihu": {
      if (host !== "zhuanlan.zhihu.com") return null;
      // Exclude /p/<id>/edit (draft editor) — require exact /p/<digits>.
      const match = /^\/p\/(\d+)\/?$/.exec(path);
      return match?.[1] ? `https://zhuanlan.zhihu.com/p/${match[1]}` : null;
    }

    case "xiaohongshu": {
      if (host !== "www.xiaohongshu.com") return null;
      const explore = /^\/explore\/([0-9a-fA-F]{16,})\/?$/.exec(path);
      if (explore?.[1]) return `https://www.xiaohongshu.com/explore/${explore[1]}`;
      const discovery = /^\/discovery\/item\/([0-9a-fA-F]{16,})\/?$/.exec(path);
      if (discovery?.[1]) return `https://www.xiaohongshu.com/discovery/item/${discovery[1]}`;
      return null;
    }

    default:
      return null;
  }
}

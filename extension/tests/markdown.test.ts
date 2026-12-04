import { describe, expect, it } from "vitest";

import { markdownToHtml } from "../src/fillers/markdown.js";

describe("markdownToHtml", () => {
  it("converts headings, emphasis, links, lists, blockquotes, and code blocks cleanly", () => {
    const md = [
      "# 主标题",
      "",
      "普通段落，包含**粗体**、*斜体*、~~删除线~~、`行内代码`和[Banyan](https://example.com/banyan)。",
      "",
      "## 小节",
      "",
      "- 项目 A",
      "- 项目 B",
      "",
      "1. 第一步",
      "2. 第二步",
      "",
      "> 引用说明",
      "",
      "```python",
      'print("hello")',
      "```",
    ].join("\n");

    const html = markdownToHtml(md);
    expect(html).toContain("<h1>主标题</h1>");
    expect(html).toContain("<h2>小节</h2>");
    expect(html).toContain("<strong>粗体</strong>");
    expect(html).toContain("<em>斜体</em>");
    expect(html).toContain("<del>删除线</del>");
    expect(html).toContain("<code>行内代码</code>");
    expect(html).toContain('<a href="https://example.com/banyan">Banyan</a>');
    expect(html).toContain("<ul>");
    expect(html).toContain("<li>项目 A</li>");
    expect(html).toContain("<ol>");
    expect(html).toContain("<li>第一步</li>");
    expect(html).toContain("<blockquote>");
    expect(html).toContain('<pre><code class="language-python">');
  });

  it("escapes raw HTML and strips unsafe URL schemes", () => {
    const md = [
      '<script>alert("xss")</script>',
      '<img src="x" onerror="alert(1)">',
      "[bad](javascript:alert(1))",
      "![badimg](data:text/html,<script>alert(1)</script>)",
      "[ok](mailto:hello@example.com)",
    ].join("\n\n");

    const html = markdownToHtml(md);
    expect(html).not.toContain("<script>");
    expect(html).not.toContain("<img");
    expect(html).not.toContain("javascript:");
    expect(html).not.toContain("data:text/html");
    expect(html).toContain("&lt;script&gt;");
    expect(html).toContain("&lt;img");
    expect(html).toContain("bad");
    expect(html).toContain('href="mailto:hello@example.com"');

    // Verify rendered DOM contains zero executable elements or unsafe links.
    const container = document.createElement("div");
    container.innerHTML = html;
    expect(container.querySelectorAll("script, img, iframe")).toHaveLength(0);
    const links = [...container.querySelectorAll("a")];
    expect(links).toHaveLength(1);
    expect(links[0]?.getAttribute("href")).toBe("mailto:hello@example.com");
  });

  it("strips protocol-relative URLs while preserving safe relative paths and fragments", () => {
    const md = [
      "[proto](//evil.example/phish)",
      "[slash](/\\evil.example/phish)",
      "[rel](/docs/guide)",
      "[frag](#section-1)",
    ].join("\n\n");

    const html = markdownToHtml(md);
    expect(html).not.toContain("//evil.example");
    expect(html).not.toContain("/\\evil.example");
    expect(html).toContain('<a href="/docs/guide">rel</a>');
    expect(html).toContain('<a href="#section-1">frag</a>');

    const container = document.createElement("div");
    container.innerHTML = html;
    const hrefs = [...container.querySelectorAll("a")].map((a) => a.getAttribute("href"));
    expect(hrefs).toEqual(["/docs/guide", "#section-1"]);
  });

  it("returns empty string for empty input", () => {
    expect(markdownToHtml("")).toBe("");
  });
});

import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { Window } from "happy-dom";
import { describe, expect, it, vi } from "vitest";

import { fill, hasFiller, type FillFile, type TaskPayload } from "../src/fillers/index.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FIXTURES_DIR = path.join(__dirname, "fixtures");

const FAST_OPTS = {
  waitTimeoutMs: 50,
  pollIntervalMs: 10,
  stepDelayMs: 0,
  postUploadTimeoutMs: 200,
};

function loadFixture(name: string, url = "https://example.test/"): { window: Window; doc: Document } {
  const html = readFileSync(path.join(FIXTURES_DIR, name), "utf8");
  const win = new Window({ url });
  win.document.write(html);
  return { window: win, doc: win.document as unknown as Document };
}

function makeFile(name: string, mime: string, bytes = "demo-bytes"): File {
  return new File([bytes], name, { type: mime });
}

function makeFillFile(
  name: string,
  mime: string,
  role: "cover" | "inline" | "video" = "inline",
  position = 0,
): FillFile {
  return {
    file: makeFile(name, mime),
    role,
    kind: mime.startsWith("video/") ? "video" : "image",
    position,
  };
}

function basePayload(overrides: Partial<TaskPayload>): TaskPayload {
  return {
    platform: "x",
    content_type: "dynamic",
    title: null,
    body: "",
    tags: [],
    thread: [],
    extra: {},
    media: [],
    publish_url: "https://x.com/compose/post",
    fields: [],
    ...overrides,
  };
}

describe("fillers registry", () => {
  it("registers fillers matching backend extension_fills and leaves unverified platforms to fallback", () => {
    expect(hasFiller("x", "dynamic")).toBe(true);
    expect(hasFiller("x", "video")).toBe(true);
    expect(hasFiller("x", "post")).toBe(true);
    expect(hasFiller("bilibili", "video")).toBe(true);
    expect(hasFiller("bilibili", "article")).toBe(true);
    expect(hasFiller("bilibili", "dynamic")).toBe(true);
    expect(hasFiller("xiaohongshu", "dynamic")).toBe(true);
    expect(hasFiller("xiaohongshu", "video")).toBe(false);
    expect(hasFiller("zhihu", "article")).toBe(true);
  });
});

describe("X filler (x:dynamic & x:video)", () => {
  it("fills body via synthetic text/plain paste and attaches images without clicking Post", async () => {
    const { doc } = loadFixture("x-compose.html", "https://x.com/compose/post");
    const editor = doc.querySelector<HTMLElement>('[data-testid="tweetTextarea_0"]')!;
    const fileInput = doc.querySelector<HTMLInputElement>('[data-testid="fileInput"]')!;
    const tweetBtn = doc.querySelector<HTMLButtonElement>('[data-testid="tweetButton"]')!;

    let pastedText = "";
    editor.addEventListener("paste", (e) => {
      const ce = e as ClipboardEvent;
      pastedText = ce.clipboardData?.getData("text/plain") ?? "";
      editor.textContent = pastedText;
    });

    let changeEvents = 0;
    fileInput.addEventListener("change", () => {
      changeEvents += 1;
    });

    const onPublishClick = vi.fn();
    tweetBtn.addEventListener("click", onPublishClick);

    const payload = basePayload({
      platform: "x",
      content_type: "dynamic",
      body: "Banyan 0.1 发布\nhttps://example.com #banyan #indie",
      media: [
        { material_id: "m1", role: "inline", position: 0, kind: "image", mime: "image/png", sha256: "a", width: 800, height: 600 },
        { material_id: "m2", role: "inline", position: 1, kind: "image", mime: "image/jpeg", sha256: "b", width: 800, height: 600 },
      ],
      fields: ["body", "media"],
    });

    const result = await fill(
      doc,
      payload,
      payload.fields,
      [
        makeFillFile("banyan-media-1.png", "image/png", "inline", 0),
        makeFillFile("banyan-media-2.jpg", "image/jpeg", "inline", 1),
      ],
      FAST_OPTS,
    );

    expect(result.filled).toEqual(["body", "media"]);
    expect(result.unfilled).toEqual([]);
    expect(pastedText).toBe("Banyan 0.1 发布\nhttps://example.com #banyan #indie");
    expect(editor.textContent).toBe(payload.body);
    expect(changeEvents).toBe(1);
    expect(fileInput.files?.length).toBe(2);
    expect(fileInput.files?.[0]?.name).toBe("banyan-media-1.png");
    expect(onPublishClick).not.toHaveBeenCalled();
  });

  it("still marks media filled when React onChange resets input.value immediately", async () => {
    const { doc } = loadFixture("x-compose.html", "https://x.com/compose/post");
    const editor = doc.querySelector<HTMLElement>('[data-testid="tweetTextarea_0"]')!;
    const fileInput = doc.querySelector<HTMLInputElement>('[data-testid="fileInput"]')!;

    editor.addEventListener("paste", (e) => {
      editor.textContent = (e as ClipboardEvent).clipboardData?.getData("text/plain") ?? "";
    });
    let receivedCount = 0;
    fileInput.addEventListener("change", () => {
      receivedCount = fileInput.files?.length ?? 0;
      // Simulate React clearing the input right after reading event.target.files.
      Object.defineProperty(fileInput, "files", { value: [], configurable: true, writable: true });
    });

    const payload = basePayload({
      platform: "x",
      content_type: "dynamic",
      body: "Post with screenshots",
      media: [
        { material_id: "m1", role: "inline", position: 0, kind: "image", mime: "image/webp", sha256: "a", width: 1920, height: 1200 },
        { material_id: "m2", role: "inline", position: 1, kind: "image", mime: "image/webp", sha256: "b", width: 1920, height: 1200 },
      ],
      fields: ["body", "media"],
    });

    const result = await fill(
      doc,
      payload,
      payload.fields,
      [
        makeFillFile("banyan-media-1.webp", "image/webp", "inline", 0),
        makeFillFile("banyan-media-2.webp", "image/webp", "inline", 1),
      ],
      FAST_OPTS,
    );

    expect(receivedCount).toBe(2);
    expect(result.filled).toEqual(["body", "media"]);
    expect(result.unfilled).toEqual([]);
  });

  it("does not mark media as unfilled for text-only X posts", async () => {
    const { doc } = loadFixture("x-compose.html", "https://x.com/compose/post");
    const payload = basePayload({
      platform: "x",
      content_type: "dynamic",
      body: "Just text, no images",
      media: [],
      fields: ["body", "media"],
    });

    const result = await fill(doc, payload, payload.fields, [], FAST_OPTS);
    expect(result.filled).toEqual(["body"]);
    expect(result.unfilled).toEqual([]);
  });

  it("handles x:video (1 video) and notes un-filled threads without clicking Add", async () => {
    const { doc } = loadFixture("x-compose.html", "https://x.com/compose/post");
    const addBtn = doc.querySelector<HTMLButtonElement>('[data-testid="addButton"]')!;
    const onAddClick = vi.fn();
    addBtn.addEventListener("click", onAddClick);

    const payload = basePayload({
      platform: "x",
      content_type: "video",
      body: "Video post #demo",
      thread: ["Second tweet in thread"],
      media: [
        { material_id: "v1", role: "video", position: 0, kind: "video", mime: "video/mp4", sha256: "v", width: 1920, height: 1080 },
      ],
      fields: ["body", "media"],
    });

    const result = await fill(
      doc,
      payload,
      payload.fields,
      [makeFillFile("banyan-video-1.mp4", "video/mp4", "video", 0)],
      FAST_OPTS,
    );

    expect(result.filled).toEqual(["body", "media"]);
    expect(result.unfilled).toEqual([]);
    expect(result.notes?.length).toBe(1);
    expect(onAddClick).not.toHaveBeenCalled();
  });

  it("marks media unfilled when payload expects media but download provided no files", async () => {
    const { doc } = loadFixture("x-compose.html", "https://x.com/compose/post");
    const payload = basePayload({
      platform: "x",
      content_type: "dynamic",
      body: "Post with missing media",
      media: [
        { material_id: "m1", role: "inline", position: 0, kind: "image", mime: "image/png", sha256: "a", width: 800, height: 600 },
      ],
      fields: ["body", "media"],
    });

    const result = await fill(doc, payload, payload.fields, [], FAST_OPTS);
    expect(result.filled).toEqual(["body"]);
    expect(result.unfilled).toEqual(["media"]);
  });

  it("reports body and media as unfilled when X composer dialog is absent", async () => {
    const win = new Window({ url: "https://x.com/compose/post" });
    win.document.write("<!doctype html><html><body><div id='empty'></div></body></html>");
    const doc = win.document as unknown as Document;

    const payload = basePayload({
      platform: "x",
      content_type: "dynamic",
      body: "Cannot find composer",
      media: [
        { material_id: "m1", role: "inline", position: 0, kind: "image", mime: "image/png", sha256: "a", width: 100, height: 100 },
      ],
      fields: ["body", "media"],
    });

    const result = await fill(
      doc,
      payload,
      payload.fields,
      [makeFillFile("a.png", "image/png", "inline", 0)],
      FAST_OPTS,
    );
    expect(result.filled).toEqual([]);
    expect(result.unfilled).toEqual(["body", "media"]);
  });
});

describe("Bilibili video filler (bilibili:video)", () => {
  it("uploads video first, waits for SPA metadata form, fills title, Quill body via execCommand, and tags via Enter", async () => {
    const { doc } = loadFixture(
      "bilibili-video-upload.html",
      "https://member.bilibili.com/platform/upload/video/frame",
    );

    const unrelatedImageInput = doc.querySelector<HTMLInputElement>(".unrelated-cover-input")!;
    const videoInput = doc.querySelector<HTMLInputElement>('.bcc-upload input[type="file"]')!;
    const slot = doc.querySelector<HTMLElement>("#metadata-slot")!;

    const enteredTags: string[] = [];
    let titleInputEvents = 0;
    let bodyPasteCalled = false;
    const onSubmitClick = vi.fn();

    // Simulate Bilibili SPA mounting the metadata form after video file selection.
    videoInput.addEventListener("change", () => {
      setTimeout(() => {
        slot.innerHTML = `
          <div class="video-title">
            <input class="input-val" type="text" maxlength="80" placeholder="请输入稿件标题" value="banyan-video-1" />
          </div>
          <div class="desc-text">
            <div class="ql-editor" contenteditable="true" data-placeholder="填写更全面的相关信息"></div>
          </div>
          <div class="tag-input-wrp">
            <input class="input-val" type="text" placeholder="按回车键Enter创建标签" />
          </div>
          <button type="button" class="submit-add">立即投稿</button>
        `;
        const titleEl = slot.querySelector<HTMLInputElement>(".video-title input.input-val")!;
        titleEl.addEventListener("input", () => {
          titleInputEvents += 1;
        });

        const qlEditor = slot.querySelector<HTMLElement>(".ql-editor")!;
        qlEditor.addEventListener("paste", () => {
          bodyPasteCalled = true;
        });

        const tagInput = slot.querySelector<HTMLInputElement>(".tag-input-wrp input.input-val")!;
        tagInput.addEventListener("keydown", (e) => {
          if ((e as KeyboardEvent).key === "Enter" && tagInput.value.trim()) {
            enteredTags.push(tagInput.value.trim());
            tagInput.value = "";
          }
        });

        const submitBtn = slot.querySelector<HTMLButtonElement>(".submit-add")!;
        submitBtn.addEventListener("click", onSubmitClick);
      }, 20);
    });

    // Mock Quill 1.x's execCommand('insertText') behavior on Document.
    const execCalls: Array<{ cmd: string; value?: string }> = [];
    (doc as unknown as { execCommand: (cmd: string, showUI?: boolean, value?: string) => boolean }).execCommand = (
      cmd: string,
      _showUI?: boolean,
      value?: string,
    ) => {
      execCalls.push({ cmd, value });
      if (cmd === "insertText") {
        const ql = doc.querySelector<HTMLElement>(".ql-editor");
        if (ql && value !== undefined) {
          ql.textContent = value;
          return true;
        }
      }
      return true;
    };

    const payload = basePayload({
      platform: "bilibili",
      content_type: "video",
      title: "Banyan 架构实战演示",
      body: "第一段简介。\n\n第二段详细说明。",
      tags: ["开源", "工具", "效率"],
      media: [
        { material_id: "v1", role: "video", position: 0, kind: "video", mime: "video/mp4", sha256: "v", width: 1920, height: 1080 },
        { material_id: "c1", role: "cover", position: 1, kind: "image", mime: "image/jpeg", sha256: "c", width: 1920, height: 1080 },
      ],
      publish_url: "https://member.bilibili.com/platform/upload/video/frame",
      fields: ["body", "media", "tags", "title"],
    });

    const result = await fill(
      doc,
      payload,
      payload.fields,
      [
        makeFillFile("banyan-video-1.mp4", "video/mp4", "video", 0),
        makeFillFile("banyan-cover-2.jpg", "image/jpeg", "cover", 1),
      ],
      FAST_OPTS,
    );

    expect(result.filled).toEqual(["media", "title", "body", "tags"]);
    expect(result.unfilled).toEqual([]);
    // Skipped the unrelated image-only input and used the video upload input.
    expect(unrelatedImageInput.files?.length ?? 0).toBe(0);
    expect(videoInput.files?.length).toBe(1);
    expect(videoInput.files?.[0]?.name).toBe("banyan-video-1.mp4");

    const titleEl = doc.querySelector<HTMLInputElement>(".video-title input.input-val")!;
    expect(titleEl.value).toBe("Banyan 架构实战演示");
    expect(titleInputEvents).toBeGreaterThanOrEqual(1);

    // Quill 1.x must use execCommand('insertText'), NOT synthetic paste.
    expect(bodyPasteCalled).toBe(false);
    expect(execCalls.some((c) => c.cmd === "insertText" && c.value === payload.body)).toBe(true);
    expect(doc.querySelector(".ql-editor")?.textContent).toBe(payload.body);

    expect(enteredTags).toEqual(["开源", "工具", "效率"]);
    expect(onSubmitClick).not.toHaveBeenCalled();
  });

  it("reports title/body/tags as unfilled when form never appears after upload", async () => {
    const { doc } = loadFixture(
      "bilibili-video-upload.html",
      "https://member.bilibili.com/platform/upload/video/frame",
    );
    const payload = basePayload({
      platform: "bilibili",
      content_type: "video",
      title: "Title",
      body: "Description",
      tags: ["tag1"],
      media: [
        { material_id: "v1", role: "video", position: 0, kind: "video", mime: "video/mp4", sha256: "v", width: 1920, height: 1080 },
      ],
      publish_url: "https://member.bilibili.com/platform/upload/video/frame",
      fields: ["body", "media", "tags", "title"],
    });

    const result = await fill(
      doc,
      payload,
      payload.fields,
      [makeFillFile("demo.mp4", "video/mp4", "video", 0)],
      { waitTimeoutMs: 20, pollIntervalMs: 10, stepDelayMs: 0, postUploadTimeoutMs: 30 },
    );

    expect(result.filled).toEqual(["media"]);
    expect(result.unfilled).toEqual(["title", "body", "tags"]);
  });

  it("short-circuits metadata form waits when video file is missing instead of stalling 3x waitTimeoutMs", async () => {
    const { doc } = loadFixture(
      "bilibili-video-upload.html",
      "https://member.bilibili.com/platform/upload/video/frame",
    );
    const payload = basePayload({
      platform: "bilibili",
      content_type: "video",
      title: "Title",
      body: "Description",
      tags: ["tag1"],
      media: [
        { material_id: "v1", role: "video", position: 0, kind: "video", mime: "video/mp4", sha256: "v", width: 1920, height: 1080 },
      ],
      publish_url: "https://member.bilibili.com/platform/upload/video/frame",
      fields: ["body", "media", "tags", "title"],
    });

    const started = Date.now();
    const result = await fill(doc, payload, payload.fields, [], {
      waitTimeoutMs: 500,
      pollIntervalMs: 50,
      stepDelayMs: 0,
      postUploadTimeoutMs: 1000,
    });
    const elapsed = Date.now() - started;

    expect(result.filled).toEqual([]);
    expect(result.unfilled).toEqual(["media", "title", "body", "tags"]);
    expect(elapsed).toBeLessThan(250);
  });
});

describe("Bilibili article filler (bilibili:article)", () => {
  it("fills title and converts Markdown to HTML for ProseMirror synthetic paste", async () => {
    const { doc } = loadFixture(
      "bilibili-article-editor.html",
      "https://member.bilibili.com/york/read-editor",
    );
    const titleEl = doc.querySelector<HTMLTextAreaElement>("textarea.title-input__inner")!;
    const editor = doc.querySelector<HTMLElement>(".ProseMirror")!;
    const publishBtn = doc.querySelector<HTMLButtonElement>(".publish-btn")!;

    let pastedHtml = "";
    let pastedText = "";
    editor.addEventListener("paste", (e) => {
      const ce = e as ClipboardEvent;
      pastedHtml = ce.clipboardData?.getData("text/html") ?? "";
      pastedText = ce.clipboardData?.getData("text/plain") ?? "";
      editor.innerHTML = pastedHtml;
    });
    const onPublishClick = vi.fn();
    publishBtn.addEventListener("click", onPublishClick);

    const payload = basePayload({
      platform: "bilibili",
      content_type: "article",
      title: "Banyan 专栏测试",
      body: "# 标题\n\n这是**加粗**和[链接](https://example.com)。\n\n- 列表一\n- 列表二\n\n> 引用一段话\n\n```ts\nconst x = 1;\n```",
      publish_url: "https://member.bilibili.com/platform/upload/text/edit",
      fields: ["body", "title"],
    });

    const result = await fill(doc, payload, payload.fields, [], FAST_OPTS);
    expect(result.filled).toEqual(["title", "body"]);
    expect(result.unfilled).toEqual([]);
    expect(titleEl.value).toBe("Banyan 专栏测试");
    expect(pastedText).toBe(payload.body);
    expect(pastedHtml).toContain("<h1>标题</h1>");
    expect(pastedHtml).toContain("<strong>加粗</strong>");
    expect(pastedHtml).toContain('<a href="https://example.com/">链接</a>');
    expect(pastedHtml).toContain("<ul>");
    expect(pastedHtml).toContain("<blockquote>");
    expect(pastedHtml).toContain("<pre><code");
    expect(onPublishClick).not.toHaveBeenCalled();
  });

  it("reaches into same-origin /york/read-editor iframe when invoked on top document", async () => {
    const parentWin = new Window({ url: "https://member.bilibili.com/platform/upload/text/edit" });
    parentWin.document.write(
      '<!doctype html><html><body><iframe src="https://member.bilibili.com/york/read-editor"></iframe></body></html>',
    );
    const parentDoc = parentWin.document as unknown as Document;
    const iframe = parentDoc.querySelector("iframe")!;

    const { doc: subDoc } = loadFixture(
      "bilibili-article-editor.html",
      "https://member.bilibili.com/york/read-editor",
    );
    Object.defineProperty(iframe, "contentDocument", { value: subDoc, configurable: true });

    let pastedHtml = "";
    subDoc.querySelector<HTMLElement>(".ProseMirror")!.addEventListener("paste", (e) => {
      pastedHtml = (e as ClipboardEvent).clipboardData?.getData("text/html") ?? "";
    });

    const longTitle = "超长标题".repeat(15); // 60 chars > maxlength 50
    const payload = basePayload({
      platform: "bilibili",
      content_type: "article",
      title: longTitle,
      body: "## 副标题\n\n正文内容",
      publish_url: "https://member.bilibili.com/platform/upload/text/edit",
      fields: ["body", "title"],
    });

    const result = await fill(parentDoc, payload, payload.fields, [], FAST_OPTS);
    expect(result.filled).toEqual(["title", "body"]);
    expect(result.unfilled).toEqual([]);
    expect(subDoc.querySelector<HTMLTextAreaElement>("textarea.title-input__inner")!.value).toBe(
      longTitle,
    );
    expect(pastedHtml).toContain("<h2>副标题</h2>");
    expect(result.notes?.[0]).toContain("50");
  });

  it("pastes inline image files into ProseMirror alongside title and body while skipping cover", async () => {
    const { doc } = loadFixture(
      "bilibili-article-editor.html",
      "https://member.bilibili.com/york/read-editor",
    );
    const editor = doc.querySelector<HTMLElement>(".ProseMirror")!;
    const pastedFiles: string[] = [];
    let pastedHtml = "";

    editor.addEventListener("paste", (e) => {
      const ce = e as ClipboardEvent;
      const html = ce.clipboardData?.getData("text/html") ?? "";
      if (html) pastedHtml = html;
      const files = ce.clipboardData?.files;
      if (files && files.length > 0) {
        for (let i = 0; i < files.length; i++) {
          const f = files[i];
          if (f) pastedFiles.push(f.name);
        }
      }
    });

    const payload = basePayload({
      platform: "bilibili",
      content_type: "article",
      title: "带配图的 B 站专栏",
      body: "## 第一节\n\n正文内容",
      media: [
        { material_id: "c1", role: "cover", position: 0, kind: "image", mime: "image/webp", sha256: "c", width: 1920, height: 1200 },
        { material_id: "m1", role: "inline", position: 1, kind: "image", mime: "image/webp", sha256: "a", width: 1920, height: 1200 },
        { material_id: "m2", role: "inline", position: 2, kind: "image", mime: "image/png", sha256: "b", width: 1280, height: 720 },
      ],
      publish_url: "https://member.bilibili.com/platform/upload/text/edit",
      fields: ["body", "media", "title"],
    });

    const result = await fill(
      doc,
      payload,
      payload.fields,
      [
        makeFillFile("banyan-cover-1.webp", "image/webp", "cover", 0),
        makeFillFile("banyan-media-2.webp", "image/webp", "inline", 1),
        makeFillFile("banyan-media-3.png", "image/png", "inline", 2),
      ],
      FAST_OPTS,
    );

    expect(result.filled).toEqual(["title", "body", "media"]);
    expect(result.unfilled).toEqual([]);
    expect(pastedHtml).toContain("<h2>第一节</h2>");
    expect(pastedFiles).toEqual(["banyan-media-2.webp", "banyan-media-3.png"]);
  });
});

describe("Bilibili dynamic filler (bilibili:dynamic)", () => {
  it("fills body via synthetic paste and never clicks publish", async () => {
    const { doc } = loadFixture("bilibili-dynamic.html", "https://t.bilibili.com/");
    const editor = doc.querySelector<HTMLElement>(".bili-rich-textarea__inner")!;
    const publishBtn = doc.querySelector<HTMLButtonElement>(".bili-dyn-publishing__submit")!;

    let pastedText = "";
    editor.addEventListener("paste", (e) => {
      pastedText = (e as ClipboardEvent).clipboardData?.getData("text/plain") ?? "";
      editor.textContent = pastedText;
    });
    const onPublishClick = vi.fn();
    publishBtn.addEventListener("click", onPublishClick);

    const payload = basePayload({
      platform: "bilibili",
      content_type: "dynamic",
      body: "今天试了 Banyan 预填 #开源# #效率#",
      publish_url: "https://t.bilibili.com/",
      fields: ["body"],
    });

    const result = await fill(doc, payload, payload.fields, [], FAST_OPTS);
    expect(result.filled).toEqual(["body"]);
    expect(result.unfilled).toEqual([]);
    expect(pastedText).toBe("今天试了 Banyan 预填 #开源# #效率#");
    expect(onPublishClick).not.toHaveBeenCalled();
  });

  it("walks open shadow roots if a composer is wrapped in a web component", async () => {
    const win = new Window({ url: "https://t.bilibili.com/" });
    win.document.write("<!doctype html><html><body><div id='host'></div></body></html>");
    const doc = win.document as unknown as Document;
    const host = doc.querySelector("#host")!;
    const shadow = host.attachShadow({ mode: "open" });
    shadow.innerHTML = '<div class="bili-rich-textarea__inner" contenteditable="true"></div>';

    let pastedText = "";
    shadow.querySelector(".bili-rich-textarea__inner")!.addEventListener("paste", (e) => {
      pastedText = (e as ClipboardEvent).clipboardData?.getData("text/plain") ?? "";
    });

    const payload = basePayload({
      platform: "bilibili",
      content_type: "dynamic",
      body: "Shadow DOM dynamic post",
      publish_url: "https://t.bilibili.com/",
      fields: ["body"],
    });

    const result = await fill(doc, payload, payload.fields, [], FAST_OPTS);
    expect(result.filled).toEqual(["body"]);
    expect(pastedText).toBe("Shadow DOM dynamic post");
  });
});

describe("Zhihu article filler (zhihu:article)", () => {
  it("fills React title, Markdown HTML body, and inline images while skipping doc-import & cover inputs", async () => {
    const { doc } = loadFixture("zhihu-write.html", "https://zhuanlan.zhihu.com/write");
    const titleEl = doc.querySelector<HTMLTextAreaElement>("label.WriteIndex-titleInput textarea")!;
    const editor = doc.querySelector<HTMLElement>(".public-DraftEditor-content")!;
    const docImportInput = doc.querySelector<HTMLInputElement>("#zhihu-doc-import")!;
    const inlineImgInput = doc.querySelector<HTMLInputElement>("#zhihu-inline-images")!;
    const coverInput = doc.querySelector<HTMLInputElement>("input.UploadPicture-input")!;
    const publishBtn = doc.querySelector<HTMLButtonElement>(".PublishPanel-triggerButton")!;

    const trackerSetValue = vi.fn();
    Object.defineProperty(titleEl, "_valueTracker", {
      value: { setValue: trackerSetValue },
      configurable: true,
    });

    let pastedHtml = "";
    editor.addEventListener("paste", (e) => {
      pastedHtml = (e as ClipboardEvent).clipboardData?.getData("text/html") ?? "";
      editor.innerHTML = pastedHtml;
    });

    const onDocImportChange = vi.fn();
    docImportInput.addEventListener("change", onDocImportChange);
    const onCoverChange = vi.fn();
    coverInput.addEventListener("change", onCoverChange);
    let inlineUploaded = 0;
    inlineImgInput.addEventListener("change", () => {
      inlineUploaded = inlineImgInput.files?.length ?? 0;
    });
    const onPublishClick = vi.fn();
    publishBtn.addEventListener("click", onPublishClick);

    const payload = basePayload({
      platform: "zhihu",
      content_type: "article",
      title: "Banyan MCP 护栏架构拆解",
      body: "## 架构设计\n\n采用**乐观锁**与人工审核。",
      media: [
        { material_id: "m1", role: "inline", position: 0, kind: "image", mime: "image/webp", sha256: "a", width: 1920, height: 1200 },
        { material_id: "m2", role: "inline", position: 1, kind: "image", mime: "image/png", sha256: "b", width: 1280, height: 720 },
      ],
      publish_url: "https://zhuanlan.zhihu.com/write",
      fields: ["body", "media", "title"],
    });

    const result = await fill(
      doc,
      payload,
      payload.fields,
      [
        makeFillFile("banyan-media-1.webp", "image/webp", "inline", 0),
        makeFillFile("banyan-media-2.png", "image/png", "inline", 1),
      ],
      FAST_OPTS,
    );

    expect(result.filled).toEqual(["title", "body", "media"]);
    expect(result.unfilled).toEqual([]);
    expect(titleEl.value).toBe("Banyan MCP 护栏架构拆解");
    expect(trackerSetValue).toHaveBeenCalled();
    expect(pastedHtml).toContain("<h2>架构设计</h2>");
    expect(pastedHtml).toContain("<strong>乐观锁</strong>");
    expect(inlineUploaded).toBe(2);
    expect(onDocImportChange).not.toHaveBeenCalled();
    expect(onCoverChange).not.toHaveBeenCalled();
    expect(onPublishClick).not.toHaveBeenCalled();
  });
});

describe("Xiaohongshu dynamic filler (xiaohongshu:dynamic)", () => {
  it("uploads images first, waits for editor form mount, then fills title and ProseMirror body without clicking Publish", async () => {
    const { doc } = loadFixture(
      "xiaohongshu-publish.html",
      "https://creator.xiaohongshu.com/publish/publish?from=menu&target=image",
    );
    const fileInput = doc.querySelector<HTMLInputElement>("input.upload-input")!;
    const formHost = doc.querySelector<HTMLElement>("#xhs-form-host")!;
    const publishBtn = doc.querySelector<HTMLButtonElement>(".publishBtn")!;

    let uploadedNames: string[] = [];
    let pastedBody = "";
    fileInput.addEventListener("change", () => {
      uploadedNames = Array.from(fileInput.files ?? []).map((f) => f.name);
      // Simulate Xiaohongshu mounting the editor form only after images are attached.
      formHost.innerHTML = `
        <div class="publish-page-content-base">
          <div class="edit-container">
            <input type="text" class="d-text" placeholder="填写标题会有更多赞哦" />
            <div class="tiptap ProseMirror" contenteditable="true"></div>
          </div>
        </div>
      `;
      const bodyEditor = formHost.querySelector<HTMLElement>(".tiptap.ProseMirror")!;
      bodyEditor.addEventListener("paste", (e) => {
        pastedBody = (e as ClipboardEvent).clipboardData?.getData("text/plain") ?? "";
        bodyEditor.textContent = pastedBody;
      });
    });

    const onPublishClick = vi.fn();
    publishBtn.addEventListener("click", onPublishClick);

    const payload = basePayload({
      platform: "xiaohongshu",
      content_type: "dynamic",
      title: "开源自托管多平台运营工具Banyan",
      body: "一稿成林的自托管工具。\n\n#开源项目# #自托管#",
      media: [
        { material_id: "m1", role: "inline", position: 0, kind: "image", mime: "image/png", sha256: "a", width: 900, height: 1200 },
        { material_id: "m2", role: "inline", position: 1, kind: "image", mime: "image/png", sha256: "b", width: 900, height: 1200 },
      ],
      publish_url: "https://creator.xiaohongshu.com/publish/publish?from=menu&target=image",
      fields: ["body", "media", "title"],
    });

    const result = await fill(
      doc,
      payload,
      payload.fields,
      [
        makeFillFile("banyan-media-1.png", "image/png", "inline", 0),
        makeFillFile("banyan-media-2.png", "image/png", "inline", 1),
      ],
      FAST_OPTS,
    );

    expect(result.filled).toEqual(["media", "title", "body"]);
    expect(result.unfilled).toEqual([]);
    expect(uploadedNames).toEqual(["banyan-media-1.png", "banyan-media-2.png"]);
    expect(formHost.querySelector<HTMLInputElement>("input.d-text")!.value).toBe(
      "开源自托管多平台运营工具Banyan",
    );
    expect(pastedBody).toBe("一稿成林的自托管工具。\n\n#开源项目# #自托管#");
    expect(onPublishClick).not.toHaveBeenCalled();
  });

  it("refuses video-only upload input and reports fields cleanly unfilled", async () => {
    const win = new Window({ url: "https://creator.xiaohongshu.com/publish/publish?from=menu&target=video" });
    win.document.write(
      '<!doctype html><html><body><input type="file" class="upload-input" accept=".mp4,.mov" /></body></html>',
    );
    const doc = win.document as unknown as Document;

    const payload = basePayload({
      platform: "xiaohongshu",
      content_type: "dynamic",
      title: "测试标题",
      body: "正文",
      media: [
        { material_id: "m1", role: "inline", position: 0, kind: "image", mime: "image/png", sha256: "a", width: 900, height: 1200 },
      ],
      publish_url: "https://creator.xiaohongshu.com/publish/publish?from=menu&target=image",
      fields: ["body", "media", "title"],
    });

    const result = await fill(
      doc,
      payload,
      payload.fields,
      [makeFillFile("banyan-media-1.png", "image/png", "inline", 0)],
      FAST_OPTS,
    );

    expect(result.filled).toEqual([]);
    expect(result.unfilled).toEqual(["media", "title", "body"]);
  });
});

describe("Fallback filler (xiaohongshu:video, unknown)", () => {
  it("returns empty filled/unfilled cleanly when extension_fills is empty", async () => {
    const { doc } = loadFixture(
      "xiaohongshu-publish.html",
      "https://creator.xiaohongshu.com/publish/publish?from=menu&target=video",
    );
    const input = doc.querySelector<HTMLInputElement>("input")!;
    const payload = basePayload({
      platform: "xiaohongshu",
      content_type: "video",
      title: "小红书视频",
      body: "正文 #标签#",
      publish_url: "https://creator.xiaohongshu.com/publish/publish?from=menu&target=video",
      fields: [],
    });

    const result = await fill(doc, payload, payload.fields, [], FAST_OPTS);
    expect(result).toEqual({ filled: [], unfilled: [] });
    expect(input.files?.length ?? 0).toBe(0);
  });

  it("reports all requested fields as unfilled for unsupported platforms without mutating DOM", async () => {
    const { doc } = loadFixture(
      "xiaohongshu-publish.html",
      "https://creator.xiaohongshu.com/publish/publish?from=menu&target=video",
    );
    const input = doc.querySelector<HTMLInputElement>("input")!;
    const payload = basePayload({
      platform: "xiaohongshu",
      content_type: "video",
      title: "小红书视频",
      body: "正文",
      publish_url: "https://creator.xiaohongshu.com/publish/publish?from=menu&target=video",
      fields: ["title", "body"],
    });

    const result = await fill(doc, payload, payload.fields, [], FAST_OPTS);
    expect(result).toEqual({ filled: [], unfilled: ["title", "body"] });
    expect(input.files?.length ?? 0).toBe(0);
  });
});

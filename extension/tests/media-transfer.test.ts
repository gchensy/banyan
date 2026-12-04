import { describe, expect, it } from "vitest";

import type { TaskPayload } from "../src/fillers/types.js";
import {
  base64ToBytes,
  bytesToBase64,
  filenameForMedia,
  MediaTransferAssembler,
  readFixedChunks,
  selectMediaIndicesToDownload,
} from "../src/media-transfer.js";

describe("selectMediaIndicesToDownload", () => {
  const payload: TaskPayload = {
    platform: "bilibili",
    content_type: "video",
    title: "Demo",
    body: "Desc",
    tags: [],
    publish_url: "https://member.bilibili.com/platform/upload/video/frame",
    fields: ["media", "title", "body", "tags"],
    media: [
      { material_id: "m0", role: "cover", position: 0, kind: "image", mime: "image/jpeg", sha256: "a", width: 1920, height: 1080 },
      { material_id: "m1", role: "video", position: 1, kind: "video", mime: "video/mp4", sha256: "b", width: 1920, height: 1080 },
      { material_id: "m2", role: "inline", position: 2, kind: "image", mime: "image/png", sha256: "c", width: 800, height: 600 },
    ],
  };

  it("downloads only non-cover media when fields includes media but not cover", () => {
    expect(selectMediaIndicesToDownload(payload, ["media", "title"])).toEqual([1, 2]);
  });

  it("downloads only cover when fields includes cover only", () => {
    expect(selectMediaIndicesToDownload(payload, ["cover"])).toEqual([0]);
  });

  it("downloads nothing when neither media nor cover is requested", () => {
    expect(selectMediaIndicesToDownload(payload, ["body", "title"])).toEqual([]);
  });
});

describe("filenameForMedia", () => {
  it("derives appropriate file extensions from MIME types", () => {
    expect(
      filenameForMedia(
        { material_id: "1", role: "video", position: 0, kind: "video", mime: "video/mp4", sha256: null, width: null, height: null },
        0,
      ),
    ).toBe("banyan-video-1.mp4");

    expect(
      filenameForMedia(
        { material_id: "2", role: "inline", position: 1, kind: "image", mime: null, sha256: null, width: null, height: null },
        1,
        "image/webp; charset=binary",
      ),
    ).toBe("banyan-media-2.webp");
  });
});

describe("chunked streaming transfer", () => {
  it("round-trips binary data across multiple chunks into a reconstructed File", async () => {
    const totalSize = 10_000;
    const original = new Uint8Array(totalSize);
    for (let i = 0; i < totalSize; i++) {
      original[i] = (i * 37 + 13) & 0xff;
    }

    // Stream with uneven network chunks to verify re-framing into fixed-size IPC chunks.
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(original.subarray(0, 777));
        controller.enqueue(original.subarray(777, 4500));
        controller.enqueue(original.subarray(4500, totalSize));
        controller.close();
      },
    });
    const response = new Response(stream, {
      headers: { "Content-Type": "video/mp4" },
    });

    const assembler = new MediaTransferAssembler();
    assembler.start("t1:0", {
      index: 0,
      filename: "banyan-video-1.mp4",
      mime: "video/mp4",
      role: "video",
      kind: "video",
      position: 0,
    });

    const chunkLengths: number[] = [];
    for await (const chunk of readFixedChunks(response, 2048)) {
      chunkLengths.push(chunk.byteLength);
      assembler.appendChunk("t1:0", bytesToBase64(chunk));
    }

    expect(chunkLengths).toEqual([2048, 2048, 2048, 2048, 1808]);

    const assembled = assembler.finish("t1:0");
    expect(assembled.file.name).toBe("banyan-video-1.mp4");
    expect(assembled.file.type).toBe("video/mp4");
    expect(assembled.file.size).toBe(totalSize);

    const outBytes = new Uint8Array(await assembled.file.arrayBuffer());
    expect(outBytes).toEqual(original);
  });

  it("round-trips base64 encoding for arbitrary byte values 0..255", () => {
    const allBytes = new Uint8Array(256);
    for (let i = 0; i < 256; i++) allBytes[i] = i;
    expect(base64ToBytes(bytesToBase64(allBytes))).toEqual(allBytes);
  });
});

import assert from "node:assert/strict";
import { describe, it } from "node:test";
import type { ImageAttachment } from "../src/types.ts";
import { applyTrace } from "../src/utils/activity.ts";
import {
  DEFAULT_IMAGE_LIMITS,
  IMAGE_ACCEPT,
  VISUAL_SPEECH_LIMIT,
  canSend,
  chatRequestBody,
  checkImageFile,
  formatBytes,
  imageFilesFrom,
  isUploading,
  readyImages,
  spokenVisualReply,
  uploadErrorMessage,
} from "../src/utils/images.ts";

const MB = 1024 * 1024;
const file = (name: string, type: string, size: number) => ({ name, type, size });
let n = 0;
const item = (status: ImageAttachment["status"], id?: string): ImageAttachment => ({
  key: `k${(n += 1)}`,
  name: "shot.png",
  previewUrl: "blob:preview",
  status,
  id,
});

describe("image file checks (before upload)", () => {
  it("accepts the supported types within the limits", () => {
    for (const type of ["image/png", "image/jpeg", "image/webp", "image/gif", "IMAGE/PNG"]) {
      assert.equal(checkImageFile(file("a", type, 1000), DEFAULT_IMAGE_LIMITS, 0), null);
    }
    assert.equal(IMAGE_ACCEPT, "image/png,image/jpeg,image/webp,image/gif");
  });

  it("rejects unsupported types, empty files and oversized files with a readable reason", () => {
    assert.match(checkImageFile(file("photo.heic", "image/heic", 10), DEFAULT_IMAGE_LIMITS, 0) ?? "", /photo\.heic: unsupported type/);
    assert.match(checkImageFile(file("doc.pdf", "application/pdf", 10), DEFAULT_IMAGE_LIMITS, 0) ?? "", /unsupported type/);
    assert.match(checkImageFile(file("vector.svg", "image/svg+xml", 10), DEFAULT_IMAGE_LIMITS, 0) ?? "", /unsupported type/);
    assert.equal(checkImageFile(file("blank.png", "image/png", 0), DEFAULT_IMAGE_LIMITS, 0), "blank.png is empty.");
    assert.equal(checkImageFile(file("big.png", "image/png", 11 * MB), DEFAULT_IMAGE_LIMITS, 0), "big.png is larger than 10 MB.");
  });

  it("enforces the images-per-message limit, including limits from the server", () => {
    assert.match(checkImageFile(file("a.png", "image/png", 1), DEFAULT_IMAGE_LIMITS, 4) ?? "", /up to 4 images/);
    const two = { ...DEFAULT_IMAGE_LIMITS, max_images_per_message: 2 };
    assert.equal(checkImageFile(file("a.png", "image/png", 1), two, 1), null);
    assert.match(checkImageFile(file("a.png", "image/png", 1), two, 2) ?? "", /up to 2 images/);
  });

  it("leaves a file the browser cannot type to the server's content check", () => {
    assert.equal(checkImageFile(file("clipboard", "", 500), DEFAULT_IMAGE_LIMITS, 0), null);
  });

  it("formats sizes", () => {
    assert.equal(formatBytes(512), "512 B");
    assert.equal(formatBytes(2048), "2 KB");
    assert.equal(formatBytes(10 * MB), "10 MB");
    assert.equal(formatBytes(1.5 * MB), "1.5 MB");
  });
});

describe("attachments in the composer", () => {
  it("sends text only, images only, or both, but never while an upload is in flight", () => {
    assert.equal(canSend("", []), false);
    assert.equal(canSend("   ", []), false);
    assert.equal(canSend("hello", []), true);
    assert.equal(canSend("", [item("ready", "a")]), true);
    assert.equal(canSend("describe", [item("ready", "a")]), true);
    assert.equal(canSend("describe", [item("ready", "a"), item("uploading")]), false);
    assert.equal(canSend("", [item("uploading")]), false);
  });

  it("collects only uploaded images", () => {
    const items = [item("ready", "a"), item("uploading"), item("ready", "b")];
    assert.deepEqual(readyImages(items).map((i) => i.id), ["a", "b"]);
    assert.equal(isUploading(items), true);
    assert.equal(isUploading(readyImages(items)), false);
  });
});

describe("chat request body", () => {
  it("is exactly as before for text-only messages", () => {
    assert.equal(JSON.stringify(chatRequestBody("hi", null)), JSON.stringify({ message: "hi", session_id: null }));
    assert.equal(JSON.stringify(chatRequestBody("hi", "s1", [])), JSON.stringify({ message: "hi", session_id: "s1" }));
  });

  it("adds the image ids for image messages, including image-only questions", () => {
    assert.deepEqual(chatRequestBody("what is this?", "s1", ["a", "b"]), { message: "what is this?", session_id: "s1", image_ids: ["a", "b"] });
    assert.deepEqual(chatRequestBody("", null, ["a"]), { message: "", session_id: null, image_ids: ["a"] });
  });
});

describe("upload errors", () => {
  it("explains failures in plain words", () => {
    assert.equal(uploadErrorMessage(0, "Could not reach http://x"), "the server could not be reached.");
    assert.equal(uploadErrorMessage(404, "Not Found"), "image upload is not available on this server.");
    assert.equal(uploadErrorMessage(415, "Unsupported image type. Use a PNG, JPEG, WebP or GIF image."), "Unsupported image type. Use a PNG, JPEG, WebP or GIF image.");
    assert.equal(uploadErrorMessage(413, "The image is larger than 10 MB."), "The image is larger than 10 MB.");
    assert.equal(uploadErrorMessage(500, ""), "the upload failed.");
  });
});

describe("paste and drop", () => {
  it("takes only image files and ignores text pastes", () => {
    const png = new File(["x"], "shot.png", { type: "image/png" });
    const pdf = new File(["x"], "doc.pdf", { type: "application/pdf" });
    assert.deepEqual(imageFilesFrom({ files: [png, pdf] as unknown as FileList }), [png]);
    assert.deepEqual(imageFilesFrom({ files: [] as unknown as FileList }), []);
    assert.deepEqual(imageFilesFrom(null), []);
  });
});

describe("spoken replies to image messages", () => {
  it("speaks short answers in full", () => {
    assert.equal(spokenVisualReply("  It is a bar chart of monthly sales.  "), "It is a bar chart of monthly sales.");
  });

  it("speaks only the start of a long answer and points to the history", () => {
    const sentence = "This line of the scanned page reads exactly as follows. ";
    const long = sentence.repeat(40);
    const spoken = spokenVisualReply(long);
    assert.ok(spoken.length < VISUAL_SPEECH_LIMIT + 80);
    assert.ok(spoken.endsWith("The full answer is in your conversation history."));
    assert.ok(spoken.startsWith("This line of the scanned page"));
    const unbroken = "x".repeat(2000);
    assert.ok(spokenVisualReply(unbroken).includes("…"));
  });
});

describe("vision in the activity panel", () => {
  it("shows a Vision row from the backend's vision trace step, alongside the usual rows", () => {
    const events = applyTrace(
      [],
      [
        { stage: "input", detail: "Request received" },
        { stage: "vision", detail: "1 image attached" },
        { stage: "tool_selected", detail: "Selected tool: calculator" },
        { stage: "tool_result", detail: "'calculator' completed successfully", duration_ms: 3 },
        { stage: "output", detail: "Response generated" },
      ],
      "t1"
    );
    assert.equal(events.length, 2);
    assert.deepEqual(
      { name: events[0].name, kind: events[0].kind, status: events[0].status, detail: events[0].detail },
      { name: "Vision", kind: "vision", status: "completed", detail: "1 image attached" }
    );
    assert.equal(events[1].name, "calculator");
    assert.equal(events[1].status, "completed");
  });
});

import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { applyTrace } from "../src/utils/activity.ts";
import {
  DEFAULT_IMAGE_LIMITS,
  MAX_WORKSPACE_IMAGES,
  askedWhichImage,
  chatRequestBody,
  checkWorkspaceImageFile,
  expiryLabel,
  usedWorkspaceImage,
} from "../src/utils/images.ts";

const MB = 1024 * 1024;
const file = (name: string, type: string, size: number) => ({ name, type, size });

describe("Workspace image uploads (checked before upload; the server re-checks)", () => {
  it("accepts supported images and rejects other types, empty and oversized files", () => {
    assert.equal(checkWorkspaceImageFile(file("circuit.png", "image/png", 1000), DEFAULT_IMAGE_LIMITS, 0), null);
    assert.equal(checkWorkspaceImageFile(file("shot.webp", "image/webp", 1000), DEFAULT_IMAGE_LIMITS, 3), null);
    assert.match(checkWorkspaceImageFile(file("doc.pdf", "application/pdf", 10), DEFAULT_IMAGE_LIMITS, 0) ?? "", /unsupported type/);
    assert.equal(checkWorkspaceImageFile(file("blank.png", "image/png", 0), DEFAULT_IMAGE_LIMITS, 0), "blank.png is empty.");
    assert.equal(checkWorkspaceImageFile(file("big.png", "image/png", 11 * MB), DEFAULT_IMAGE_LIMITS, 0), "big.png is larger than 10 MB.");
  });

  it("is not limited by the images-per-message count, only by the Workspace size", () => {
    assert.equal(checkWorkspaceImageFile(file("a.png", "image/png", 1), DEFAULT_IMAGE_LIMITS, 4), null);
    assert.match(
      checkWorkspaceImageFile(file("a.png", "image/png", 1), DEFAULT_IMAGE_LIMITS, MAX_WORKSPACE_IMAGES) ?? "",
      /holds up to 20 images/
    );
  });

  it("describes how long an image stays", () => {
    assert.equal(expiryLabel(1500), "expires in 25 min");
    assert.equal(expiryLabel(30), "expires in under a minute");
    assert.equal(expiryLabel(0), "expired");
  });
});

describe("chat request body with Workspace images", () => {
  it("is exactly as before when no Workspace image is named", () => {
    assert.equal(JSON.stringify(chatRequestBody("hi", "s1", [], [])), JSON.stringify({ message: "hi", session_id: "s1" }));
    assert.equal(JSON.stringify(chatRequestBody("x", null, ["a"])), JSON.stringify({ message: "x", session_id: null, image_ids: ["a"] }));
  });

  it("adds the Workspace ids for the Ask button", () => {
    assert.deepEqual(chatRequestBody("", "s1", [], ["w1"]), { message: "", session_id: "s1", workspace_image_ids: ["w1"] });
  });
});

describe("Workspace image turns", () => {
  const used = [
    { stage: "input", detail: "Request received" },
    { stage: "workspace_image", detail: "Using Workspace image circuit" },
    { stage: "vision", detail: "1 image attached" },
    { stage: "output", detail: "Response generated" },
  ];
  const asked = [
    { stage: "input", detail: "Request received" },
    { stage: "workspace_image_choice", detail: "Asked which Workspace image to use (2 candidates)" },
  ];

  it("recognises a turn that used a Workspace image (shortened speech) or asked which one (listen for the answer)", () => {
    assert.equal(usedWorkspaceImage(used), true);
    assert.equal(askedWhichImage(used), false);
    assert.equal(usedWorkspaceImage(asked), false);
    assert.equal(askedWhichImage(asked), true);
    assert.equal(usedWorkspaceImage([{ stage: "vision", detail: "1 image attached" }]), false);
  });

  it("shows Vision rows in the activity panel, alongside the usual rows", () => {
    const events = applyTrace([], used, "t1");
    assert.deepEqual(
      events.map((e) => [e.name, e.kind, e.status, e.detail]),
      [
        ["Vision", "vision", "completed", "Using Workspace image circuit"],
        ["Vision", "vision", "completed", "1 image attached"],
      ]
    );
    assert.equal(applyTrace([], asked, "t2")[0].detail, "Asked which Workspace image to use (2 candidates)");
  });
});

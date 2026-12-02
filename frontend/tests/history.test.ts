import assert from "node:assert/strict";
import { describe, it } from "node:test";
import type { LedgerEntry } from "../src/types.ts";
import {
  conversationSummary,
  countLabel,
  errorMessageOf,
  formatSubmittedAt,
  fullSubmittedAt,
  isLongEntry,
  recordSubmission,
  submissionTimestamp,
  truncateTitle,
} from "../src/utils/history.ts";

const ISO = "2026-11-30T13:12:05.000Z"; // 18:42:05 in Asia/Kolkata

describe("History timestamps", () => {
  it("records the submission moment as ISO 8601 UTC", () => {
    assert.equal(submissionTimestamp(new Date(ISO)), ISO);
  });

  it("formats in the given (or local) timezone, with seconds", () => {
    assert.equal(formatSubmittedAt(ISO, { locale: "en-GB", timeZone: "Asia/Kolkata" }), "30 Nov 2026, 18:42:05");
    assert.equal(formatSubmittedAt(ISO, { locale: "en-GB", timeZone: "UTC" }), "30 Nov 2026, 13:12:05");
    assert.match(fullSubmittedAt(ISO, { locale: "en-GB", timeZone: "Asia/Kolkata" }) ?? "", /Monday,? 30 November 2026.*18:42:05/);
  });

  it("shows nothing for a missing or invalid time instead of a wrong one", () => {
    assert.equal(formatSubmittedAt(undefined), null);
    assert.equal(formatSubmittedAt("not a date"), null);
    assert.equal(fullSubmittedAt(null), null);
  });

  it("applies the server's recorded time and model to that entry only", () => {
    const entries: LedgerEntry[] = [
      { id: "e1", role: "user", text: "hello", at: "2026-11-30T13:12:00.000Z" },
      { id: "e2", role: "alfred", text: "Good evening" },
      { id: "e3", role: "user", text: "again", at: "2026-11-30T13:13:00.000Z" },
    ];
    const next = recordSubmission(entries, "e1", { submitted_at: "2026-11-30T18:42:01+05:30", model: "claude-opus-5.5" });
    assert.deepEqual(next[0], { id: "e1", role: "user", text: "hello", at: "2026-11-30T13:12:01.000Z", model: "claude-opus-5.5" });
    assert.equal(next[1], entries[1]);
    assert.equal(next[2], entries[2]);
    assert.equal(next.length, 3); // never adds or reorders entries
  });

  it("keeps the local time when the server reports none (older server), and is a no-op without an entry", () => {
    const entries: LedgerEntry[] = [{ id: "e1", role: "user", text: "hi", at: ISO }];
    assert.equal(recordSubmission(entries, "e1", {}), entries);
    assert.equal(recordSubmission(entries, null, { submitted_at: ISO, model: "m" }), entries);
    assert.equal(recordSubmission(entries, "e1", { submitted_at: "garbage" }), entries);
    assert.equal(recordSubmission(entries, "e1", { model: "gemini-2.0-flash" })[0].model, "gemini-2.0-flash");
  });
});

import { dayKey, dayLabel, groupLedgerByDay } from "../src/utils/history.ts";

describe("History grouped by day", () => {
  const opts = { locale: "en-GB", timeZone: "Asia/Kolkata" };
  const now = new Date("2026-12-02T10:00:00.000Z"); // 15:30 on 2 Dec in Asia/Kolkata

  it("labels today, yesterday and older days in the user's timezone", () => {
    assert.equal(dayLabel("2026-12-02T01:00:00.000Z", now, opts), "Today");
    assert.equal(dayLabel("2026-12-01T10:00:00.000Z", now, opts), "Yesterday");
    assert.match(dayLabel("2026-11-30T13:12:05.000Z", now, opts), /^Mon,? 30 Nov$/);
    assert.match(dayLabel("2025-03-04T10:00:00.000Z", now, opts), /Tue,? 4 Mar,? 2025/);
  });

  it("uses the local day, not the UTC day, for the boundary", () => {
    // 20:00 UTC on 1 Dec is already 01:30 on 2 Dec in Kolkata
    assert.equal(dayKey("2026-12-01T20:00:00.000Z", { timeZone: "Asia/Kolkata" }), "2026-12-02");
    assert.equal(dayKey("2026-12-01T20:00:00.000Z", { timeZone: "UTC" }), "2026-12-01");
    assert.equal(dayKey("nope"), null);
  });

  it("puts a heading where the day changes, keeps every entry in order, and attaches untimed replies to the day before", () => {
    const entries: LedgerEntry[] = [
      { id: "a", role: "system", text: "Welcome" },
      { id: "b", role: "user", text: "hi", at: "2026-12-01T10:00:00.000Z" },
      { id: "c", role: "alfred", text: "hello" },
      { id: "d", role: "user", text: "later", at: "2026-12-01T11:00:00.000Z" },
      { id: "e", role: "user", text: "today", at: "2026-12-02T09:00:00.000Z" },
      { id: "f", role: "alfred", text: "reply" },
    ];
    const rows = groupLedgerByDay(entries, now, opts);
    assert.deepEqual(rows.map((r) => (r.type === "day" ? `# ${r.label}` : r.entry.id)), ["a", "# Yesterday", "b", "c", "d", "# Today", "e", "f"]);
    assert.deepEqual(rows.filter((r) => r.type === "entry").map((r) => (r.type === "entry" ? r.number : 0)), [1, 2, 3, 4, 5, 6]);
  });

  it("returns nothing for an empty History and no headings when no entry has a time", () => {
    assert.deepEqual(groupLedgerByDay([], now, opts), []);
    const rows = groupLedgerByDay([{ id: "x", role: "user", text: "t" }], now, opts);
    assert.equal(rows.length, 1);
  });
});


describe("History header and entry presentation", () => {
  const entry = (over: Partial<LedgerEntry>): LedgerEntry => ({ id: "e", role: "user", text: "", ...over });

  it("has no summary until the user has said something", () => {
    assert.equal(conversationSummary([]), null);
    assert.equal(conversationSummary([entry({ role: "alfred", text: "Good evening, Sir." })]), null);
  });

  it("titles the conversation by the first user message and counts messages (not notes)", () => {
    const summary = conversationSummary([
      entry({ id: "1", text: "  What is   the weather\nin Pune? ", at: "2026-12-02T10:00:00.000Z" }),
      entry({ id: "2", role: "alfred", text: "Sunny." }),
      entry({ id: "3", role: "system", text: "Error: boom" }),
      entry({ id: "4", text: "Thanks" }),
    ]);
    assert.deepEqual(summary, { title: "What is the weather in Pune?", messages: 3, startedAt: "2026-12-02T10:00:00.000Z" });
  });

  it("copes with image-only questions and a missing time", () => {
    const image = conversationSummary([entry({ text: "", images: [{ url: "blob:x", name: "a.png" }] })]);
    assert.equal(image?.title, "Question about an image");
    assert.equal(image?.startedAt, null);
    assert.equal(conversationSummary([entry({ text: "", at: "not a date" })])?.title, "Conversation");
  });

  it("shortens long titles at a word boundary", () => {
    const long = "Remind me to call the doctor tomorrow at nine and then book the dentist for next week";
    const title = truncateTitle(long, 40);
    assert.ok(title.length <= 40 && title.endsWith("…"), title);
    assert.ok(!title.includes("  "));
    assert.equal(truncateTitle("short"), "short");
    assert.ok(truncateTitle("x".repeat(300)).length <= 64);
  });

  it("labels counts and folds only long messages", () => {
    assert.equal(countLabel(1), "1 message");
    assert.equal(countLabel(2), "2 messages");
    assert.equal(isLongEntry("short"), false);
    assert.equal(isLongEntry("x".repeat(701)), true);
    assert.equal(isLongEntry(Array.from({ length: 13 }, () => "line").join("\n")), true);
  });

  it("recognises error notes only", () => {
    assert.equal(errorMessageOf({ role: "system", text: "Error: Could not reach the server" }), "Could not reach the server");
    assert.equal(errorMessageOf({ role: "system", text: "Cancelled. Nothing was changed." }), null);
    assert.equal(errorMessageOf({ role: "alfred", text: "Error: not an error note" }), null);
    assert.equal(errorMessageOf({ role: "system", text: "Error:" }), "Something went wrong.");
  });
});

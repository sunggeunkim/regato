import { describe, expect, it } from "vitest";

import {
  activeSource,
  canSubmit,
  emptySource,
  fileChipLabel,
  fileRefusalReason,
  urlLocked,
  withFile,
  withoutFile,
} from "./uploadSource";

const video = (name = "talk.mp4", type = "video/mp4", size = 1000) => ({
  name,
  type,
  size,
});

describe("choosing a file", () => {
  it("clears the URL and locks the URL input, so no both-set state can exist", () => {
    const typed = { ...emptySource(), url: "https://youtu.be/abc" };

    const chosen = withFile(typed, video());

    expect(chosen.file).toEqual(video());
    expect(chosen.url).toBe("");
  });

  it("refuses a non-video file, leaving the source as it was", () => {
    const typed = { ...emptySource(), url: "https://youtu.be/abc" };

    const refused = withFile(typed, video("notes.pdf", "application/pdf"));

    expect(refused).toEqual(typed);
  });

  it("accepts any video container, not just mp4", () => {
    const chosen = withFile(emptySource(), video("raw.mov", "video/quicktime"));

    expect(chosen.file).toEqual(video("raw.mov", "video/quicktime"));
  });
});

describe("refusing a file", () => {
  it("says why, rather than ignoring the drop and leaving the user guessing", () => {
    expect(fileRefusalReason(video("notes.pdf", "application/pdf"))).toMatch(
      /notes\.pdf/
    );
  });

  it("has no complaint about a video", () => {
    expect(fileRefusalReason(video())).toBeNull();
  });

  it("accepts a file the browser could not identify, letting the server judge", () => {
    // Browsers report an empty type for containers they do not know, and
    // ffmpeg reads the format from the bytes anyway. Refusing here would
    // block a perfectly good video for the sake of a guess the browser
    // declined to make.
    const unknown = video("lecture.mkv", "");

    expect(fileRefusalReason(unknown)).toBeNull();
    expect(withFile(emptySource(), unknown).file).toEqual(unknown);
  });
});

describe("the URL input while a file is chosen", () => {
  it("is locked, so typing a URL alongside a file is impossible", () => {
    expect(urlLocked(withFile(emptySource(), video()))).toBe(true);
    expect(urlLocked(emptySource())).toBe(false);
  });

  it("unlocks again when the file is removed via the chip", () => {
    const removed = withoutFile(withFile(emptySource(), video()));

    expect(removed).toEqual(emptySource());
    expect(urlLocked(removed)).toBe(false);
  });
});

describe("which source is active", () => {
  it("names the file when one is chosen, the URL when one is typed", () => {
    expect(activeSource(withFile(emptySource(), video()))).toBe("file");
    expect(activeSource({ ...emptySource(), url: "https://youtu.be/abc" })).toBe("url");
  });

  it("reports no source for an empty form, and a whitespace URL is no URL", () => {
    expect(activeSource(emptySource())).toBeNull();
    expect(activeSource({ ...emptySource(), url: "   " })).toBeNull();
  });
});

describe("whether the form can submit", () => {
  const withUrl = { ...emptySource(), url: "https://youtu.be/abc" };
  const ready = {
    source: withUrl,
    mode: "ai",
    segments: [],
    platformCount: 1,
    busy: false,
  };

  it("submits from either source, identically", () => {
    expect(canSubmit(ready)).toBe(true);
    expect(canSubmit({ ...ready, source: withFile(emptySource(), video()) })).toBe(true);
  });

  it("requires a source", () => {
    expect(canSubmit({ ...ready, source: emptySource() })).toBe(false);
  });

  it("requires at least one platform", () => {
    expect(canSubmit({ ...ready, platformCount: 0 })).toBe(false);
  });

  it("refuses while an upload or submit is already in flight", () => {
    expect(canSubmit({ ...ready, busy: true })).toBe(false);
  });

  it("gates manual mode on a segment whose end is after its start", () => {
    const manual = (segments) => canSubmit({ ...ready, mode: "manual", segments });

    expect(manual([{ start: "", end: "", title: "" }])).toBe(false);
    expect(manual([{ start: "10", end: "5", title: "" }])).toBe(false);
    expect(manual([{ start: "10", end: "25", title: "" }])).toBe(true);
    // One valid segment is enough even beside an unfinished row.
    expect(manual([
      { start: "", end: "", title: "" },
      { start: "10", end: "25", title: "" },
    ])).toBe(true);
  });
});

describe("the file chip", () => {
  it("shows the name and a size a person can read", () => {
    expect(fileChipLabel(video("talk.mp4", "video/mp4", 1_600_000_000))).toBe(
      "talk.mp4 (1.6 GB)"
    );
    expect(fileChipLabel(video("short.mov", "video/quicktime", 240_000_000))).toBe(
      "short.mov (240 MB)"
    );
    expect(fileChipLabel(video("tiny.mp4", "video/mp4", 350_000))).toBe(
      "tiny.mp4 (350 KB)"
    );
  });
});

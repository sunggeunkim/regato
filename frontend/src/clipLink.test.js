import { describe, expect, it } from "vitest";

import { clipPath, clipUrl, pinLinkedClip } from "./clipLink";

describe("clipPath", () => {
  it("is the in-app path of the job page with the clip pinned", () => {
    expect(clipPath("j1", "c2")).toBe("/jobs/j1/clips/c2");
  });
});

describe("clipUrl", () => {
  it("is the job page's address with the clip named after it", () => {
    expect(clipUrl("https://regamoment.com", "j1", "c2")).toBe(
      "https://regamoment.com/jobs/j1/clips/c2",
    );
  });
});

const A = { id: "a1", index: 0 };
const B = { id: "b2", index: 1 };
const C = { id: "c3", index: 2 };

describe("pinLinkedClip", () => {
  it("pins nothing and keeps every clip in the list when no clip is linked", () => {
    expect(pinLinkedClip([A, B, C], undefined)).toEqual({
      pinned: null,
      rest: [A, B, C],
      missing: false,
    });
  });

  it("pins the linked clip and leaves the others in their original order", () => {
    expect(pinLinkedClip([A, B, C], "b2")).toEqual({
      pinned: B,
      rest: [A, C],
      missing: false,
    });
  });

  it("reports a linked clip the job no longer has, and pins nothing", () => {
    expect(pinLinkedClip([A, B, C], "deleted-or-split")).toEqual({
      pinned: null,
      rest: [A, B, C],
      missing: true,
    });
  });

  it("reports the link as missing when a retry has cleared every clip", () => {
    expect(pinLinkedClip([], "b2")).toEqual({ pinned: null, rest: [], missing: true });
  });
});

import { describe, expect, it } from "vitest";

import {
  addSegmentAt,
  clipToSourceTime,
  hull,
  isOutOfOrder,
  moveSegment,
  removeSegment,
  segmentsOf,
  sourceToClipTime,
  totalDuration,
  validationError,
} from "./clipSegments";

const THREE = [
  { start: 10, end: 20 },
  { start: 50, end: 65 },
  { start: 100, end: 110 },
];

describe("reading a clip's segments", () => {
  it("uses the stored segments when there are any", () => {
    expect(segmentsOf({ segments: THREE })).toEqual(THREE);
  });

  it("falls back to the hull for a clip saved before segments existed", () => {
    expect(segmentsOf({ start_time: 5, end_time: 30 })).toEqual([
      { start: 5, end: 30 },
    ]);
  });
});

describe("duration and hull", () => {
  it("counts only the footage kept", () => {
    expect(totalDuration(THREE)).toBe(35);
  });

  it("spans the gaps for the hull, so the two differ", () => {
    expect(hull(THREE)).toEqual({ start: 10, end: 110 });
    expect(totalDuration(THREE)).toBeLessThan(hull(THREE).end - hull(THREE).start);
  });

  it("takes the outer bounds even when segments are out of order", () => {
    const shuffled = [
      { start: 100, end: 110 },
      { start: 10, end: 20 },
    ];
    expect(hull(shuffled)).toEqual({ start: 10, end: 110 });
  });
});

describe("mapping between the source video and the rendered clip", () => {
  it("places a moment in the first segment at its offset", () => {
    expect(sourceToClipTime(THREE, 15)).toBe(5);
  });

  it("shifts later segments by the footage before them, not by the gap", () => {
    // 55s is 5s into the second segment, which starts 10s into the clip.
    expect(sourceToClipTime(THREE, 55)).toBe(15);
    // 105s is 5s into the third, which starts 25s in.
    expect(sourceToClipTime(THREE, 105)).toBe(30);
  });

  it("reports a moment in a gap as not in the clip at all", () => {
    expect(sourceToClipTime(THREE, 35)).toBeNull();
  });

  it("maps back from clip time to the source moment being played", () => {
    expect(clipToSourceTime(THREE, 5)).toBe(15);
    expect(clipToSourceTime(THREE, 15)).toBe(55);
    expect(clipToSourceTime(THREE, 30)).toBe(105);
  });

  it("round-trips a moment strictly inside a segment", () => {
    for (const t of [12, 15, 55, 60, 105]) {
      expect(clipToSourceTime(THREE, sourceToClipTime(THREE, t))).toBeCloseTo(t);
    }
  });

  it("resolves a seam to the end of the earlier segment", () => {
    // A clip-time boundary is two source moments at once: the end of one
    // segment and the start of the next. Something has to win, and picking the
    // earlier one keeps playback continuous rather than jumping forward.
    expect(sourceToClipTime(THREE, 20)).toBe(10);
    expect(sourceToClipTime(THREE, 50)).toBe(10);
    expect(clipToSourceTime(THREE, 10)).toBe(20);
  });
});

describe("adding a segment", () => {
  it("inserts it by where it starts", () => {
    const { segments, error } = addSegmentAt(THREE, 80, { videoDuration: 200 });
    expect(error).toBeNull();
    expect(segments.map((s) => s.start)).toEqual([10, 50, 80, 100]);
  });

  it("refuses a moment already in the clip, which would play it twice", () => {
    const { segments, error } = addSegmentAt(THREE, 55, { videoDuration: 200 });
    expect(error).toMatch(/already in the clip/);
    expect(segments).toBe(THREE);
  });

  it("refuses when the new segment would overlap an existing one", () => {
    const { error } = addSegmentAt(THREE, 47, { length: 5, videoDuration: 200 });
    expect(error).toMatch(/overlap/);
  });

  it("clamps to the end of the video rather than running past it", () => {
    const { segments, error } = addSegmentAt(THREE, 118, {
      length: 5,
      videoDuration: 120,
    });
    expect(error).toBeNull();
    expect(segments.at(-1)).toEqual({ start: 118, end: 120 });
  });
});

describe("removing and reordering", () => {
  it("removes a segment", () => {
    const { segments } = removeSegment(THREE, 1);
    expect(segments.map((s) => s.start)).toEqual([10, 100]);
  });

  it("refuses to remove the last one, since a clip needs some footage", () => {
    const one = [{ start: 0, end: 5 }];
    const { segments, error } = removeSegment(one, 0);
    expect(error).toMatch(/at least one segment/);
    expect(segments).toBe(one);
  });

  it("moves a segment in playback order without touching its times", () => {
    const moved = moveSegment(THREE, 2, -1);
    expect(moved.map((s) => s.start)).toEqual([10, 100, 50]);
  });

  it("does nothing at the ends", () => {
    expect(moveSegment(THREE, 0, -1)).toBe(THREE);
    expect(moveSegment(THREE, 2, 1)).toBe(THREE);
  });
});

describe("what can be saved", () => {
  it("accepts a normal set", () => {
    expect(validationError(THREE)).toBeNull();
  });

  it("accepts an order the user arranged, even if not chronological", () => {
    const arranged = [
      { start: 100, end: 110 },
      { start: 10, end: 20 },
    ];
    expect(validationError(arranged)).toBeNull();
  });

  it("rejects an empty clip", () => {
    expect(validationError([])).toMatch(/at least one segment/);
  });

  it("rejects a segment that ends before it starts", () => {
    expect(validationError([{ start: 20, end: 10 }])).toMatch(/ends before/);
  });

  it("rejects a clip under a second, counting the total not each piece", () => {
    expect(validationError([{ start: 0, end: 0.4 }])).toMatch(/one second/);
    // Two short beats that add up are fine.
    expect(
      validationError([
        { start: 0, end: 0.6 },
        { start: 10, end: 10.6 },
      ]),
    ).toBeNull();
  });

  it("rejects overlapping segments however they are ordered", () => {
    expect(
      validationError([
        { start: 50, end: 60 },
        { start: 10, end: 55 },
      ]),
    ).toMatch(/overlap/);
  });
});

describe("noticing a non-chronological arrangement", () => {
  it("says so when a later moment comes first", () => {
    expect(isOutOfOrder([{ start: 100, end: 110 }, { start: 10, end: 20 }])).toBe(true);
  });

  it("says nothing for an ordinary clip", () => {
    expect(isOutOfOrder(THREE)).toBe(false);
  });
});

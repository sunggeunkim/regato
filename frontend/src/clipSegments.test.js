import { describe, expect, it } from "vitest";

import {
  addSegmentAt,
  clipToSourceTime,
  endCrossed,
  endParkedAt,
  hull,
  isOutOfOrder,
  moveSegment,
  nextPreviewStart,
  removeSegment,
  segmentsOf,
  sourceToClipTime,
  spliceEditedWords,
  splitRefusalReason,
  stoppedSegment,
  totalDuration,
  validationError,
  wordsInSegments,
  wordsInWindow,
  wordsWithinReach,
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

  it("says where the new segment landed, so the editor can select it", () => {
    const { segments, index } = addSegmentAt(THREE, 80, { videoDuration: 200 });
    expect(segments[index]).toEqual({ start: 80, end: 85 });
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

  it("appends to a set the user arranged, rather than undoing the arrangement", () => {
    const arranged = [
      { start: 100, end: 110 },
      { start: 10, end: 20 },
    ];
    const { segments, error } = addSegmentAt(arranged, 50, { videoDuration: 200 });
    expect(error).toBeNull();
    expect(segments.map((s) => s.start)).toEqual([100, 10, 50]);
  });

  it("refuses until the video's length is known, rather than guessing past its end", () => {
    // The player reports its duration a moment after the editor opens. Adding
    // before then would claim footage that may not exist, and the render would
    // come back shorter than the clip says it is.
    const { segments, error } = addSegmentAt(THREE, 80, {});
    expect(error).toMatch(/still loading/i);
    expect(segments).toBe(THREE);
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

describe("whether the playhead is somewhere the clip can be split", () => {
  it("accepts a moment inside the clip, well away from either end", () => {
    expect(splitRefusalReason(THREE, 55)).toBeNull();
  });

  it("refuses a moment in a gap, which is not part of the clip", () => {
    expect(splitRefusalReason(THREE, 30)).toMatch(/not part of this clip/);
  });

  it("refuses too near the start of the rendered clip, not of the source", () => {
    // 100.2 is 20.2 seconds into the rendered clip but only 0.2 into its own
    // segment; what matters is the rendered position, so this is fine.
    expect(splitRefusalReason(THREE, 100.2)).toBeNull();
    expect(splitRefusalReason(THREE, 10.2)).toMatch(/too close to the start/);
  });

  it("refuses too near the end of the rendered clip", () => {
    expect(splitRefusalReason(THREE, 109.8)).toMatch(/too close to the end/);
  });

  it("refuses a cut that would leave a half too short to be a clip", () => {
    // The first half keeps exactly the offset asked for, so anything under a
    // second leaves a half the backend will not save. Offering the button and
    // then failing the save is the worst of both.
    expect(splitRefusalReason(THREE, 10.7)).toMatch(/too close to the start/);
    expect(splitRefusalReason(THREE, 109.3)).toMatch(/too close to the end/);
    expect(splitRefusalReason(THREE, 11.0)).toBeNull();
    expect(splitRefusalReason(THREE, 109.0)).toBeNull();
  });

  it("measures the rendered clip even when the segments play out of order", () => {
    const arranged = [
      { start: 100, end: 110 },
      { start: 10, end: 20 },
    ];
    // Source 10.2 is 10.2 seconds into this clip, comfortably inside it, even
    // though it is 0.2 seconds into its own segment.
    expect(splitRefusalReason(arranged, 10.2)).toBeNull();
    expect(splitRefusalReason(arranged, 100.2)).toMatch(/too close to the start/);
  });
});

describe("putting a clip's edited words back among the job's", () => {
  const JOB = [
    { text: "before", start: 5, end: 8 },
    { text: "first", start: 12, end: 14 },
    { text: "gap", start: 30, end: 32 },
    { text: "second", start: 55, end: 57 },
    { text: "after", start: 200, end: 202 },
  ];
  const TWO = [
    { start: 10, end: 20 },
    { start: 50, end: 65 },
  ];

  it("keeps the dialogue between segments, which is not in the clip", () => {
    // The material in the gaps is what somebody reaches for when they want a
    // piece of it back, so losing it is losing the reason to open the editor.
    const edited = [
      { text: "FIRST", start: 12, end: 14 },
      { text: "SECOND", start: 55, end: 57 },
    ];
    expect(spliceEditedWords(JOB, edited, TWO).map((w) => w.text)).toEqual([
      "before",
      "FIRST",
      "gap",
      "SECOND",
      "after",
    ]);
  });

  it("drops a word the user deleted, without dropping the gap with it", () => {
    const edited = [{ text: "FIRST", start: 12, end: 14 }];
    expect(spliceEditedWords(JOB, edited, TWO).map((w) => w.text)).toEqual([
      "before",
      "FIRST",
      "gap",
      "after",
    ]);
  });

  it("leaves the job transcript alone when the clip has no edits of its own", () => {
    expect(spliceEditedWords(JOB, [], TWO)).toBe(JOB);
  });

  it("returns source order even for a clip whose segments play out of order", () => {
    const arranged = [
      { start: 50, end: 65 },
      { start: 10, end: 20 },
    ];
    const edited = [
      { text: "SECOND", start: 55, end: 57 },
      { text: "FIRST", start: 12, end: 14 },
    ];
    expect(spliceEditedWords(JOB, edited, arranged).map((w) => w.start)).toEqual([
      5, 12, 30, 55, 200,
    ]);
  });
});

describe("the words saved as a clip's own transcript", () => {
  const WORDS = [
    { text: "far-before", start: 5, end: 8 },
    { text: "just-before", start: 55, end: 58 },
    { text: "inside", start: 102, end: 104 },
    { text: "just-after", start: 152, end: 155 },
    { text: "far-after", start: 400, end: 402 },
  ];
  const ONE = [{ start: 100, end: 110 }];

  it("keeps the clip's words and as much either side as an edge can reach", () => {
    // 60s is what the trim controls allow, so those words are what a later
    // session can pull in - and what it would otherwise find missing.
    expect(wordsWithinReach(WORDS, ONE, 60).map((w) => w.text)).toEqual([
      "just-before",
      "inside",
      "just-after",
    ]);
  });

  it("drops the rest, rather than filing the whole video under one clip", () => {
    const saved = wordsWithinReach(WORDS, ONE, 60).map((w) => w.text);
    expect(saved).not.toContain("far-before");
    expect(saved).not.toContain("far-after");
  });

  it("reaches around every segment of a clip, not just the first", () => {
    const two = [{ start: 100, end: 110 }, { start: 380, end: 390 }];
    expect(wordsWithinReach(WORDS, two, 60).map((w) => w.text)).toContain("far-after");
  });
});

describe("the words a view of the source video can draw", () => {
  const WORDS = [
    { text: "before", start: 5, end: 8 },
    { text: "straddling", start: 19, end: 21 },
    { text: "inside", start: 30, end: 32 },
    { text: "far-later", start: 900, end: 902 },
  ];

  it("keeps what the window covers, including a word straddling an edge", () => {
    expect(wordsInWindow(WORDS, 20, 100).map((w) => w.text)).toEqual([
      "straddling",
      "inside",
    ]);
  });

  it("drops a word from a segment the window is nowhere near", () => {
    // The whole point: for a multi-segment clip these words are in the clip,
    // but the track covers one segment's surroundings and has no position for
    // them - it would pin this one past the right-hand end of itself.
    expect(wordsInWindow(WORDS, 0, 100).map((w) => w.text)).not.toContain(
      "far-later",
    );
  });
});

describe("the words a clip actually says", () => {
  const WORDS = [
    { text: "before", start: 5, end: 8 },
    { text: "first", start: 12, end: 14 },
    { text: "gap", start: 30, end: 32 },
    { text: "second", start: 52, end: 54 },
    { text: "after", start: 150, end: 152 },
  ];

  it("keeps only the words inside a segment, dropping the gaps", () => {
    expect(wordsInSegments(WORDS, THREE).map((w) => w.text)).toEqual([
      "first",
      "second",
    ]);
  });

  it("reads them in playback order, not in source order", () => {
    const arranged = [
      { start: 50, end: 65 },
      { start: 10, end: 20 },
    ];
    expect(wordsInSegments(WORDS, arranged).map((w) => w.text)).toEqual([
      "second",
      "first",
    ]);
  });
});

describe("reaching the end of a segment while playing", () => {
  it("reports the end playback ran past between two moments", () => {
    expect(endCrossed(THREE, 19.9, 20.1)).toBe(20);
  });

  it("looks past the end playback is already parked on", () => {
    // Stopping snaps to the end exactly, but a video seeks to whole frames, so
    // it can settle a hair short of it. Without this the video would stop again
    // the instant it was played, and the user could never get past the end.
    expect(endCrossed(THREE, 19.999, 20.2, 20)).toBeNull();
  });

  it("still reports the other ends while parked on one", () => {
    expect(endCrossed(THREE, 64.99, 65.01, 20)).toBe(65);
  });

  it("takes the earliest end when a stutter spans two", () => {
    // A dropped frame can hand over an interval wide enough to hold two ends.
    // Stopping at the later one would play the whole of a segment the user
    // never asked to hear.
    const close = [
      { start: 0, end: 10 },
      { start: 10.2, end: 10.5 },
    ];
    expect(endCrossed(close, 9.9, 10.6)).toBe(10);
  });

  it("takes the earliest in source time, not in playback order", () => {
    const arranged = [
      { start: 20, end: 20.5 },
      { start: 10, end: 19.9 },
    ];
    expect(endCrossed(arranged, 19.85, 20.55)).toBe(19.9);
  });

  it("does not report an end playback has already left behind", () => {
    expect(endCrossed(THREE, 20, 21)).toBeNull();
  });

  it("reports nothing while playing inside a segment", () => {
    expect(endCrossed(THREE, 12, 13)).toBeNull();
  });

  it("reports nothing for a clip with no segments", () => {
    expect(endCrossed([], 0, 1000)).toBeNull();
  });

  it("says which end the playhead is sitting on", () => {
    expect(endParkedAt(THREE, 20)).toBe(20);
  });

  it("counts the frame the video settled on as sitting on the end", () => {
    // Seeking to an end lands on a whole frame, which can be a fraction short
    // of the moment asked for. That frame is still the end as far as anyone
    // watching is concerned.
    expect(endParkedAt(THREE, 19.96)).toBe(20);
    expect(endParkedAt(THREE, 20.04)).toBe(20);
  });

  it("says nothing for a playhead parked short of an end", () => {
    // Scrubbing back to just before the end and playing has to stop there
    // again, so "near enough" stays down at the width of a frame.
    expect(endParkedAt(THREE, 19.5)).toBeNull();
    expect(endParkedAt(THREE, 12)).toBeNull();
    expect(endParkedAt(THREE, 35)).toBeNull();
  });

  it("takes the nearer end when the playhead sits between two close ones", () => {
    const close = [
      { start: 0, end: 10 },
      { start: 10.05, end: 10.12 },
    ];
    // Both ends are within a frame of 10.07; the nearer one is 10.12.
    expect(endParkedAt(close, 10.07)).toBe(10.12);
  });

  it("reports nothing for a jump, which played none of what it spanned", () => {
    // Clicking a word further along the video moves the playhead over an end
    // without playing a moment of it. Calling that reaching the end would haul
    // the playhead back to a boundary the user deliberately left.
    expect(endCrossed(THREE, 12, 55)).toBeNull();
  });
});

describe("whether the video is still stopped where it says it is", () => {
  it("names the segment whose end the playhead is resting on", () => {
    expect(stoppedSegment(THREE, 65, 65)).toBe(1);
  });

  it("says nothing once the playhead has been moved away", () => {
    // Clicking a word or dragging the scrubber leaves the boundary behind, and
    // a note still claiming the video is stopped there is simply wrong.
    expect(stoppedSegment(THREE, 65, 12)).toBe(-1);
  });

  it("says nothing when the video has not stopped at an end at all", () => {
    expect(stoppedSegment(THREE, null, 65)).toBe(-1);
  });

  it("says nothing once that boundary has been dragged somewhere else", () => {
    // The note names a segment, so it has to answer to the segments as they
    // stand. Moving the end it was talking about takes the note with it.
    const moved = [
      { start: 10, end: 20 },
      { start: 50, end: 70 },
      { start: 100, end: 110 },
    ];
    expect(stoppedSegment(moved, 65, 65)).toBe(-1);
  });

  it("counts the frame the video settled on as still being on the end", () => {
    expect(stoppedSegment(THREE, 65, 64.97)).toBe(1);
  });
});

describe("stepping a preview from one segment to the next", () => {
  it("cuts to the next segment in the arranged order", () => {
    expect(nextPreviewStart(THREE, 0, 20)).toBe(50);
  });

  it("stops rather than cutting when the end reached is not the one being played", () => {
    // A user who scrubs backwards mid-preview lands in an earlier part of the
    // video and plays out of a segment the preview was not up to. Cutting to
    // "the next one" from there jumps somewhere they did not ask to go, so the
    // end behaves like any other end and stops.
    // Playing the middle segment, which ends at 65, but playback ran out of
    // the first one instead. There is a next segment, and it is still wrong.
    expect(nextPreviewStart(THREE, 1, 20)).toBeNull();
  });

  it("stops at the last segment, which is the end of the clip", () => {
    expect(nextPreviewStart(THREE, 2, 110)).toBeNull();
  });

  it("follows the arranged order rather than source time", () => {
    const arranged = [
      { start: 100, end: 110 },
      { start: 10, end: 20 },
    ];
    expect(nextPreviewStart(arranged, 0, 110)).toBe(10);
  });

  it("stops when the segment being played has been removed underneath it", () => {
    expect(nextPreviewStart(THREE, 7, 20)).toBeNull();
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

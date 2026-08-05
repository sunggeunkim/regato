import { describe, expect, it } from "vitest";
import { buildTranscriptRows, clipCoverage, formatTimestamp } from "./transcriptRows";

// The scan this module replaces, kept here as the reference answer: for each
// segment, does any clip's inclusive range contain the segment's start?
function nestedScan(segments, clips) {
  return segments.map((seg) =>
    clips.some((clip) => seg.start >= clip.start_time && seg.start <= clip.end_time)
  );
}

function segmentsEvery(step, count) {
  return Array.from({ length: count }, (_, i) => ({
    start: i * step,
    end: i * step + step * 0.9,
    text: `segment ${i}`,
  }));
}

describe("clipCoverage", () => {
  it("agrees with the nested scan it replaces", () => {
    const segments = segmentsEvery(4.8, 400);
    // Deterministic pseudo-random clips, some overlapping, some out of order.
    let seed = 7;
    const next = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
    const clips = Array.from({ length: 25 }, () => {
      const start = next() * 1900;
      return { start_time: start, end_time: start + next() * 120 };
    });

    expect(clipCoverage(segments, clips)).toEqual(nestedScan(segments, clips));
  });

  it("counts both bounds as inside", () => {
    const segments = [{ start: 10 }, { start: 15 }, { start: 20 }, { start: 20.001 }];
    const clips = [{ start_time: 10, end_time: 20 }];

    expect(clipCoverage(segments, clips)).toEqual([true, true, true, false]);
  });

  it("does not care what order the clips arrive in", () => {
    const segments = [{ start: 5 }, { start: 50 }, { start: 500 }];
    const ordered = [
      { start_time: 0, end_time: 10 },
      { start_time: 400, end_time: 600 },
    ];
    const shuffled = [ordered[1], ordered[0]];

    expect(clipCoverage(segments, shuffled)).toEqual(clipCoverage(segments, ordered));
    expect(clipCoverage(segments, shuffled)).toEqual([true, false, true]);
  });

  it("keeps a long clip covering segments that a later short clip does not", () => {
    // The short clip starts later and ends sooner. A sweep that only remembered
    // the most recent clip's end would drop the segments inside the long one.
    const segments = [{ start: 30 }, { start: 90 }, { start: 210 }];
    const clips = [
      { start_time: 0, end_time: 200 },
      { start_time: 50, end_time: 60 },
    ];

    expect(clipCoverage(segments, clips)).toEqual([true, true, false]);
  });

  it("answers each segment on its own account when the segments arrive out of order", () => {
    const segments = [{ start: 500 }, { start: 5 }, { start: 900 }];
    const clips = [{ start_time: 400, end_time: 600 }];

    expect(clipCoverage(segments, clips)).toEqual([true, false, false]);
  });

  it("covers nothing when there are no clips, and nothing when there are no segments", () => {
    expect(clipCoverage(segmentsEvery(1, 3), [])).toEqual([false, false, false]);
    expect(clipCoverage(segmentsEvery(1, 3), undefined)).toEqual([false, false, false]);
    expect(clipCoverage([], [{ start_time: 0, end_time: 9 }])).toEqual([]);
  });

  it("does work that follows the two lists rather than their product", () => {
    // The point of the module. A counting stand-in reports how many times the
    // clip bounds are read; the nested scan reads them once per segment per
    // clip, which for an hour of speech and twenty clips is 15,000 reads per
    // render of the list.
    const segments = segmentsEvery(4.8, 750);
    let reads = 0;
    const counting = Array.from({ length: 20 }, (_, i) => ({
      get start_time() {
        reads += 1;
        return i * 170;
      },
      get end_time() {
        reads += 1;
        return i * 170 + 45;
      },
    }));

    clipCoverage(segments, counting);
    const linear = reads;

    reads = 0;
    nestedScan(segments, counting);
    const quadratic = reads;

    expect(linear).toBe(2 * counting.length);
    expect(quadratic).toBeGreaterThan(10 * linear);
  });
});

describe("formatTimestamp", () => {
  it("reads as minutes and zero-padded seconds", () => {
    expect(formatTimestamp(0)).toBe("0:00");
    expect(formatTimestamp(9.9)).toBe("0:09");
    expect(formatTimestamp(65)).toBe("1:05");
    expect(formatTimestamp(3599)).toBe("59:59");
  });
});

describe("buildTranscriptRows", () => {
  it("carries each segment's clock reading, its words and whether a clip holds it", () => {
    const segments = [
      { start: 0, end: 4, text: "first" },
      { start: 125, end: 130, text: "second" },
    ];
    const clips = [{ start_time: 100, end_time: 200 }];

    expect(buildTranscriptRows(segments, clips)).toEqual([
      { time: "0:00", text: "first", inClip: false },
      { time: "2:05", text: "second", inClip: true },
    ]);
  });
});

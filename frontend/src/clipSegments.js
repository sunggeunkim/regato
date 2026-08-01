// The arithmetic of a clip made from several ranges of the source video.
//
// Kept out of the editor component because it is the part that is easy to get
// wrong and worth testing on its own. Every function here is pure.
//
// Two timelines are involved and confusing them is the recurring bug:
//   - SOURCE time is a position in the original video.
//   - CLIP time is a position in the rendered clip, which has the gaps removed.
// A clip's duration is the sum of its segments, while its hull spans the gaps
// as well, so for a multi-segment clip the two differ.

/** A clip's segments, falling back to its hull for a clip that has none. */
export function segmentsOf(clip) {
  if (clip?.segments?.length) {
    return clip.segments.map((s) => ({ start: s.start, end: s.end }));
  }
  return [{ start: clip.start_time, end: clip.end_time }];
}

/** Total footage kept: what the viewer actually watches. */
export function totalDuration(segments) {
  return segments.reduce((sum, s) => sum + (s.end - s.start), 0);
}

/** Outer bounds across the segments, gaps included. */
export function hull(segments) {
  if (!segments.length) return { start: 0, end: 0 };
  return {
    start: Math.min(...segments.map((s) => s.start)),
    end: Math.max(...segments.map((s) => s.end)),
  };
}

/**
 * Where a source-video moment sits in the rendered clip, or null when it falls
 * in a gap and so is not in the clip at all.
 */
export function sourceToClipTime(segments, sourceTime) {
  let elapsed = 0;
  for (const s of segments) {
    if (sourceTime >= s.start && sourceTime <= s.end) {
      return elapsed + (sourceTime - s.start);
    }
    elapsed += s.end - s.start;
  }
  return null;
}

/** The source moment played at a given position in the rendered clip. */
export function clipToSourceTime(segments, clipTime) {
  let remaining = clipTime;
  for (const s of segments) {
    const length = s.end - s.start;
    if (remaining <= length) return s.start + remaining;
    remaining -= length;
  }
  const last = segments[segments.length - 1];
  return last ? last.end : 0;
}

/**
 * Insert a new segment at a source-video moment.
 *
 * Placed in the list by where it starts, so the segments a user sees stay in a
 * sensible order without silently reordering ones they arranged themselves.
 * Refuses a position already covered, since that would play the same footage
 * twice.
 */
export function addSegmentAt(segments, sourceTime, { length = 5, videoDuration } = {}) {
  const covered = segments.some((s) => sourceTime >= s.start && sourceTime <= s.end);
  if (covered) return { segments, error: "That moment is already in the clip." };

  const limit = videoDuration ?? sourceTime + length;
  const start = Math.max(0, sourceTime);
  const end = Math.min(limit, start + length);
  if (end - start < 0.1) {
    return { segments, error: "Not enough video left here to add a segment." };
  }

  const added = { start, end };
  const overlapping = segments.some((s) => added.start < s.end && added.end > s.start);
  if (overlapping) {
    return { segments, error: "That would overlap a segment already in the clip." };
  }

  const next = [...segments, added].sort((a, b) => a.start - b.start);
  return { segments: next, error: null };
}

export function removeSegment(segments, index) {
  if (segments.length <= 1) {
    return { segments, error: "A clip needs at least one segment." };
  }
  return { segments: segments.filter((_, i) => i !== index), error: null };
}

/** Move a segment earlier or later in playback order, not in source time. */
export function moveSegment(segments, index, direction) {
  const target = index + direction;
  if (target < 0 || target >= segments.length) return segments;
  const next = [...segments];
  [next[index], next[target]] = [next[target], next[index]];
  return next;
}

export function updateSegment(segments, index, { start, end }) {
  const next = segments.map((s, i) =>
    i === index ? { start: start ?? s.start, end: end ?? s.end } : s,
  );
  return next;
}

/**
 * Why this set of segments cannot be saved, or null when it can.
 *
 * Mirrors what the backend enforces, so a user is told at the point of editing
 * rather than by a failed save.
 */
export function validationError(segments) {
  if (!segments.length) return "A clip needs at least one segment.";

  for (const [i, s] of segments.entries()) {
    if (!(s.end > s.start)) return `Segment ${i + 1} ends before it starts.`;
  }
  if (totalDuration(segments) < 1) {
    return "A clip must keep at least one second of video.";
  }

  const byStart = [...segments].sort((a, b) => a.start - b.start);
  for (let i = 1; i < byStart.length; i += 1) {
    if (byStart[i].start < byStart[i - 1].end) {
      return "Two segments overlap, so the same moment would play twice.";
    }
  }
  return null;
}

/** True when the segments are not in ascending source order. */
export function isOutOfOrder(segments) {
  return segments.some((s, i) => i > 0 && s.start < segments[i - 1].start);
}

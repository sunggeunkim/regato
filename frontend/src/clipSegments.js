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
 * The list is playback order, which is the user's to decide. While it is still
 * in source order - which is every clip until somebody reorders one - the new
 * piece slots in where it belongs, so an ordinary clip stays readable. Once it
 * is not, the new piece goes on the end: rearranging what somebody arranged
 * deliberately, as a side effect of adding, would be the worse surprise.
 *
 * Refuses a position already covered, since that would play the same footage
 * twice.
 */
export function addSegmentAt(segments, sourceTime, { length = 5, videoDuration } = {}) {
  const refuse = (error) => ({ segments, index: -1, error });

  // Without the video's length there is nothing to clamp against, and a
  // segment claiming footage past the end renders shorter than it says it is -
  // which puts the clip's stored duration out of step with what it plays.
  if (!Number.isFinite(videoDuration) || videoDuration <= 0) {
    return refuse("Still loading the video - try again in a moment.");
  }

  const covered = segments.some((s) => sourceTime >= s.start && sourceTime <= s.end);
  if (covered) return refuse("That moment is already in the clip.");

  const start = Math.max(0, sourceTime);
  const end = Math.min(videoDuration, start + length);
  if (end - start < 0.1) {
    return refuse("Not enough video left here to add a segment.");
  }

  const added = { start, end };
  const overlapping = segments.some((s) => added.start < s.end && added.end > s.start);
  if (overlapping) {
    return refuse("That would overlap a segment already in the clip.");
  }

  const next = isOutOfOrder(segments)
    ? [...segments, added]
    : [...segments, added].sort((a, b) => a.start - b.start);
  return { segments: next, index: next.indexOf(added), error: null };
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

// How close to either end of the rendered clip a split may be asked for.
// Mirrors MINIMUM_SPLIT_MARGIN in the backend's clips route, so the button is
// disabled for the same reason the server would refuse. That is the same second
// a clip must keep to be a clip at all: the first half keeps exactly the offset
// asked for, so a cut closer in than one second leaves a half too short to save.
const SPLIT_MARGIN = 1.0;

/**
 * Why the clip cannot be split where the playhead is, or null when it can.
 *
 * The playhead is a source time, but the question is about the rendered clip -
 * the video the user is watching, running from 0 to the total footage kept.
 * Measuring against the source instead is the mistake this replaces: it put
 * the whole of a multi-segment clip out of reach and treated the gaps as if
 * they were part of it.
 */
export function splitRefusalReason(segments, sourceTime) {
  const offset = sourceToClipTime(segments, sourceTime);
  if (offset === null) {
    // A clip of one piece has no clip timeline - it would be a relabelled copy
    // of the one below it - so pointing there would send most users looking for
    // a control that is not on their screen. For them the playhead is simply
    // outside the clip, which the timeline they do have can fix.
    return segments.length > 1
      ? "The playhead is between segments, so it is not part of this clip. Move it using the clip timeline."
      : "The playhead is outside the clip, so there is nothing to split there. Move it inside the highlighted range.";
  }
  if (offset < SPLIT_MARGIN) {
    return "The playhead is too close to the start of the clip to split there.";
  }
  if (offset > totalDuration(segments) - SPLIT_MARGIN) {
    return "The playhead is too close to the end of the clip to split there.";
  }
  return null;
}

/**
 * The words the clip says, in the order it says them.
 *
 * A word counts as in a segment when it overlaps it at all, matching how the
 * renderer cuts: a word straddling an edge is still heard. Taking the segments
 * in turn rather than filtering the whole list keeps the result in playback
 * order, so a clip that opens on a later moment reads the way it plays.
 */
export function wordsInSegments(words, segments) {
  return segments.flatMap((s) =>
    words.filter((w) => w.end > s.start && w.start < s.end),
  );
}

/**
 * The job's transcript with the clip's edited words put back in their places.
 *
 * The editor needs both: the words as the user has edited them, and the job's
 * own words around them, since a trim can reach out and take in more.
 *
 * Which of the job's words to stand aside for is the whole question. Standing
 * aside for everything from the clip's first moment to its last drops the
 * dialogue between segments, and for a story clip that is most of the video the
 * user is looking at - material not in the clip, but exactly what somebody
 * reaches for when they want a piece of it back. Only the segments themselves
 * give way, so the gaps survive.
 *
 * The result is in source order, because that is the order the editor draws.
 */
export function spliceEditedWords(jobWords, editedWords, segments) {
  if (!editedWords.length) return jobWords;
  const inASegment = (w) => segments.some((s) => w.end > s.start && w.start < s.end);
  return [...jobWords.filter((w) => !inASegment(w)), ...editedWords].sort(
    (a, b) => a.start - b.start,
  );
}

/**
 * The words within reach of a clip: those inside its segments, plus those close
 * enough to an edge to be pulled in by extending one.
 *
 * This is what the editor saves as the clip's transcript. The backend keeps only
 * the words inside the segments and drops the rest, so the surplus is not there
 * for the render - it is there for the next edit session, which loads the saved
 * words over the job's own and would otherwise find nothing where it had
 * extended a segment.
 *
 * The reach is bounded because the clip is: an edge can only be dragged so far.
 * Saving everything the editor happens to be holding would file a copy of the
 * whole video's transcript under each clip that was ever word-edited.
 */
export function wordsWithinReach(words, segments, reach) {
  return words.filter((w) =>
    segments.some((s) => w.end > s.start - reach && w.start < s.end + reach),
  );
}

/**
 * The words a view covering [start, end] of the source video can draw.
 *
 * The word track lays words out as a fraction of the window it is given, so a
 * word outside that window has no position on it: an earlier one is pinned to
 * the left edge, piling up with every other one, and a later one lands off the
 * right of the track. A clip's other segments can sit anywhere in the video, so
 * they have to be filtered out of the track even though they are in the clip.
 *
 * A word straddling an edge is kept, because part of it is genuinely in view.
 */
export function wordsInWindow(words, start, end) {
  return words.filter((w) => w.end > start && w.start < end);
}

// The most video one animation frame of playback can account for. A frame is
// about 17ms of wall clock and the fastest the player's own controls will go is
// double speed, so anything approaching a second was not played through.
const MAX_PLAYBACK_STEP = 1;

/**
 * The end of a segment that playback ran past between two moments, or null
 * when it ran past none.
 *
 * The editor plays the whole source video, so nothing in the player knows where
 * the clip stops. This is the question "did we just leave the clip?", asked of
 * the interval between one animation frame and the next rather than of a single
 * instant, because at 60 frames a second no exact moment is ever sampled.
 *
 * The earliest end in the interval wins. A dropped frame can hand over a window
 * wide enough to hold two of them, and stopping at the later one would play a
 * whole segment the user did not ask to hear. It is the earliest in *source*
 * time, not in playback order, because the interval is a stretch of the source
 * video and the segments may be arranged in any order over it.
 *
 * Only an interval playback could have covered counts. A wider one means the
 * playhead jumped - the user clicked a word further along, or a background tab
 * came back after the browser stopped handing out frames - and none of what it
 * spanned was played. Treating that as reaching an end would haul the playhead
 * back to a boundary the user deliberately left. The cost is that a clip's end
 * passes unmarked when the tab was hidden as it went by, which is the right way
 * round: nobody was listening.
 *
 * `ignore` is the end playback is already sitting on, from `endParkedAt`. That
 * one has been seen and is played straight through; without it the video would
 * stop again the instant it was played.
 */
export function endCrossed(segments, from, to, ignore = null) {
  const played = to - from;
  if (played <= 0 || played > MAX_PLAYBACK_STEP) return null;

  const crossed = segments
    .map((s) => s.end)
    .filter((end) => end > from && end <= to && end !== ignore);
  return crossed.length ? Math.min(...crossed) : null;
}

// How far from an end still counts as sitting on it. Seeking to a moment lands
// on a whole frame, which can be a fraction short of the one asked for, and a
// frame is 42ms even in slow footage.
const SETTLED_ON_END = 0.1;

/**
 * The segment end the playhead is sitting on, or null when it is not on one.
 *
 * This is how a video that has stopped at an end ever gets past it: the end
 * under the playhead has been seen, so playing on from there runs through it
 * rather than stopping at it again. Asked afresh of the position every time
 * playback starts, rather than remembered from the last stop - an end that is
 * remembered stays skipped after the segments have been edited into something
 * else, so a boundary dragged away and back would never be stopped at again.
 *
 * Sitting on it is a question about frames, not exact moments. Seeking to a
 * moment lands on a whole frame, which can be a fraction short of the one asked
 * for, so the nearest end within a frame counts.
 */
export function endParkedAt(segments, time) {
  const near = segments
    .map((s) => s.end)
    .filter((end) => Math.abs(end - time) <= SETTLED_ON_END);
  if (!near.length) return null;
  return near.reduce((a, b) => (Math.abs(a - time) <= Math.abs(b - time) ? a : b));
}

/**
 * Where a preview goes on reaching an end, or null when it should stop there
 * instead.
 *
 * Preview plays the clip as a clip, so the end of a segment is a cut to the
 * next one in the arranged order rather than a stop. The last one stops,
 * because that is the end of the clip.
 *
 * Which segment the preview is up to is read off the end it just reached, not
 * counted along as it goes. A count has to be kept in step with a list the user
 * can reorder, add to and delete from while the preview is running, and it is
 * not: rearranging mid-preview would leave it pointing at whatever now sits at
 * that position. Reading it off the arrangement in front of us cannot go stale,
 * and a preview whose ranges are rearranged underneath it simply carries on
 * through the new order.
 *
 * An end belonging to no segment stops, which is what a segment deleted out
 * from under a running preview leaves behind.
 */
export function nextPreviewStart(segments, end) {
  const playing = segments.findIndex((s) => s.end === end);
  if (playing === -1) return null;
  return segments[playing + 1]?.start ?? null;
}

/**
 * The segment whose end the video is stopped at, or -1 when the note about
 * having stopped there no longer describes anything true.
 *
 * Two things can make it untrue, and both are ordinary editing. The playhead
 * moves - clicking a word, dragging the scrubber, jumping to the start - and
 * the video is no longer at that boundary. Or the boundary itself moves, and
 * the note is left naming a segment that ends somewhere else now.
 *
 * So it is asked of the playhead and the segments as they stand, rather than
 * remembered from the moment playback stopped. `stoppedEnd` is null when
 * playback has not stopped at an end at all, which is every ordinary pause.
 */
export function stoppedSegment(segments, stoppedEnd, time) {
  if (endParkedAt(segments, time) !== stoppedEnd) return -1;
  return segments.findIndex((s) => s.end === stoppedEnd);
}

/** True when the segments are not in ascending source order. */
export function isOutOfOrder(segments) {
  return segments.some((s, i) => i > 0 && s.start < segments[i - 1].start);
}

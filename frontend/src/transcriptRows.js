// What the transcript list needs to know about each segment before it can draw
// a row, worked out once for the whole list rather than once per row per
// render.
//
// The list is long - an hour of speech is around 750 segments - and every row
// is a controlled input under one piece of parent state, so a single keystroke
// re-renders the lot. The per-row question "is this segment inside one of the
// job's clips?" used to be `clips.some(...)`, which walks every clip for every
// segment, on every one of those renders: 750 x 20 comparisons per keystroke
// for an hour of speech and twenty clips.
//
// Both lists are about the same timeline, so one walk over each answers it. The
// module is separate from the component for the same reason clipSegments.js and
// clipPreview.js are: the failure mode is a row highlighted for the wrong clip,
// which renders perfectly and looks like a design choice.

/** A clock reading for a position in the video, as "m:ss". */
export function formatTimestamp(seconds) {
  const minutes = Math.floor(seconds / 60);
  const rest = Math.floor(seconds % 60);
  return `${minutes}:${rest.toString().padStart(2, "0")}`;
}

/**
 * For each segment, whether its start falls inside any clip's range.
 *
 * The clips are sorted by start and swept with a forward-only pointer: once a
 * clip has started at or before the segment being asked about, it has started
 * at or before every later one too, so it never has to be looked at again -
 * only the furthest end reached so far matters. The segments are visited in
 * time order for that to hold, which has to be done explicitly because nothing
 * promises a transcript arrives sorted.
 *
 * Both bounds are inclusive, which is what the row highlight has always meant.
 */
export function clipCoverage(segments, clips) {
  const covered = new Array(segments.length).fill(false);
  if (!clips || clips.length === 0 || segments.length === 0) return covered;

  const starts = clips
    .map((clip) => ({ start: clip.start_time, end: clip.end_time }))
    .sort((a, b) => a.start - b.start);

  const order = segments
    .map((seg, index) => ({ at: seg.start, index }))
    .sort((a, b) => a.at - b.at);

  let next = 0;
  let furthestEnd = -Infinity;
  for (const { at, index } of order) {
    while (next < starts.length && starts[next].start <= at) {
      if (starts[next].end > furthestEnd) furthestEnd = starts[next].end;
      next += 1;
    }
    covered[index] = at <= furthestEnd;
  }
  return covered;
}

/** Everything a transcript row draws that does not change as the user types. */
export function buildTranscriptRows(segments, clips) {
  const covered = clipCoverage(segments, clips);
  return segments.map((seg, index) => ({
    time: formatTimestamp(seg.start),
    text: seg.text,
    inClip: covered[index],
  }));
}

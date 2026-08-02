import { clipToSourceTime, sourceToClipTime, totalDuration } from "../clipSegments";

function formatTime(seconds) {
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}:${String(s).padStart(2, "0")}`;
}

/**
 * The clip as the viewer will see it: the segments laid end to end with the
 * gaps taken out, running from 0 to the total footage kept.
 *
 * Everything else in the editor addresses the source video, because building a
 * clip means reaching anywhere in it. But splitting is a question about the
 * rendered clip - "cut it here, where I am watching" - and on the source
 * timeline most of a story clip is footage the clip does not contain, so there
 * would be nowhere valid to ask from. This is that missing surface. Clicking
 * it seeks the source player to the moment that plays at that point, so there
 * is still only one playhead and the two views cannot drift.
 *
 * Only shown for a clip of several segments. For one segment it would be a
 * relabelled copy of the timeline already below it.
 */
export default function ClipTimeline({ segments, currentTime, onSeek }) {
  const total = totalDuration(segments);
  const offset = sourceToClipTime(segments, currentTime);

  return (
    <div className="mb-3">
      <div className="flex items-baseline justify-between mb-1">
        <span className="text-xs font-medium text-gray-700">
          The clip as it plays
        </span>
        <span className="text-xs text-gray-500 font-mono">
          {offset === null ? "–:––" : formatTime(offset)} / {formatTime(total)}
        </span>
      </div>

      <div
        className="relative h-6 flex rounded overflow-hidden cursor-pointer bg-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
        role="slider"
        tabIndex={0}
        aria-label="Position in the clip as it plays"
        aria-valuemin={0}
        aria-valuemax={total}
        aria-valuenow={offset ?? 0}
        aria-valuetext={offset === null ? "between segments" : formatTime(offset)}
        onClick={(e) => {
          const box = e.currentTarget.getBoundingClientRect();
          const at = ((e.clientX - box.left) / box.width) * total;
          onSeek(clipToSourceTime(segments, at));
        }}
        // This is the only surface that positions the playhead on the rendered
        // clip, and splitting asks a question about that timeline, so without
        // keys a keyboard user could not split a multi-segment clip at all.
        onKeyDown={(e) => {
          const step = e.shiftKey ? 1 : 0.1;
          const from = offset ?? 0;
          let next = null;
          if (e.key === "ArrowLeft") next = Math.max(0, from - step);
          else if (e.key === "ArrowRight") next = Math.min(total, from + step);
          else if (e.key === "Home") next = 0;
          else if (e.key === "End") next = total;
          if (next === null) return;
          e.preventDefault();
          onSeek(clipToSourceTime(segments, next));
        }}
        title="Click or use the arrow keys to move the playhead to that moment of the clip"
      >
        {segments.map((s, i) => (
          <div
            key={`piece-${i}`}
            className={`h-full flex items-center justify-center text-[10px] text-white border-r border-white/70 last:border-r-0 ${
              i % 2 === 0 ? "bg-blue-500" : "bg-blue-400"
            }`}
            style={{ width: `${((s.end - s.start) / total) * 100}%` }}
          >
            {i + 1}
          </div>
        ))}
        {offset !== null && (
          <div
            className="absolute top-0 h-full w-0.5 bg-red-500 pointer-events-none"
            style={{ left: `${(offset / total) * 100}%` }}
          />
        )}
      </div>

      {offset === null && (
        <p className="mt-1 text-xs text-gray-500">
          The playhead is between segments, so it is nowhere on this clip. Click
          above to put it back inside.
        </p>
      )}
    </div>
  );
}

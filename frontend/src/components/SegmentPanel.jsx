import { hull, isOutOfOrder, totalDuration } from "../clipSegments";

function formatTime(seconds) {
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}:${String(s).padStart(2, "0")}`;
}

/**
 * The whole clip at a glance: where each of its segments sits in the source
 * video, and a row per segment to trim, reorder or remove.
 *
 * The strip spans the entire video rather than a window around the clip,
 * because a segment can be added from anywhere - and seeing where the pieces
 * sit relative to each other is the thing a window cannot show.
 */
export default function SegmentPanel({
  segments,
  activeIndex,
  videoDuration,
  currentTime,
  error,
  onSelect,
  onRemove,
  onMove,
  onAddHere,
  onSeek,
}) {
  const span = videoDuration || hull(segments).end || 1;
  const pct = (t) => `${Math.min(100, Math.max(0, (t / span) * 100))}%`;
  const outOfOrder = isOutOfOrder(segments);

  return (
    <div className="mb-3 border border-gray-200 rounded-lg p-3">
      <div className="flex items-center justify-between mb-2">
        <span className="text-sm font-medium text-gray-700">
          {segments.length === 1
            ? "One segment"
            : `${segments.length} segments`}{" "}
          <span className="text-gray-400 font-normal">
            · {formatTime(totalDuration(segments))} of video kept
          </span>
        </span>
        <button
          type="button"
          onClick={onAddHere}
          className="text-xs px-2 py-1 rounded bg-blue-600 hover:bg-blue-500 text-white"
        >
          + Add segment here
        </button>
      </div>

      {/* Whole video, with the clip's pieces marked on it. */}
      <div
        className="relative h-8 bg-gray-100 rounded cursor-pointer mb-2"
        onClick={(e) => {
          const box = e.currentTarget.getBoundingClientRect();
          onSeek((((e.clientX - box.left) / box.width) * span));
        }}
        title="Click to move the playhead. Anywhere outside a segment can be added."
      >
        {segments.map((s, i) => (
          <button
            type="button"
            key={`${s.start}-${s.end}-${i}`}
            onClick={(e) => {
              e.stopPropagation();
              onSelect(i);
            }}
            aria-label={`Segment ${i + 1}`}
            className={`absolute top-0 h-full rounded ${
              i === activeIndex ? "bg-blue-600" : "bg-blue-400"
            }`}
            style={{ left: pct(s.start), width: pct(s.end - s.start) }}
          />
        ))}
        <div
          className="absolute top-0 h-full w-0.5 bg-red-500 pointer-events-none"
          style={{ left: pct(currentTime) }}
        />
      </div>

      {error && (
        <p className="text-xs text-red-600 mb-2" role="alert">
          {error}
        </p>
      )}

      {outOfOrder && (
        <p className="text-xs text-amber-700 mb-2">
          These play out of order, latest arranged first. That is allowed, but
          splitting a clip arranged this way is not.
        </p>
      )}

      <ul className="space-y-1">
        {segments.map((s, i) => (
          <li
            key={`${s.start}-${s.end}-${i}`}
            className={`flex items-center gap-2 text-sm px-2 py-1 rounded ${
              i === activeIndex ? "bg-blue-50" : ""
            }`}
          >
            <button
              type="button"
              onClick={() => onSelect(i)}
              className="flex-1 text-left font-mono text-gray-700"
            >
              {i + 1}. {formatTime(s.start)} – {formatTime(s.end)}
              <span className="ml-2 text-gray-400">
                {formatTime(s.end - s.start)}
              </span>
            </button>
            <button
              type="button"
              onClick={() => onMove(i, -1)}
              disabled={i === 0}
              aria-label={`Move segment ${i + 1} earlier`}
              className="px-1 text-gray-500 disabled:opacity-30"
            >
              ↑
            </button>
            <button
              type="button"
              onClick={() => onMove(i, 1)}
              disabled={i === segments.length - 1}
              aria-label={`Move segment ${i + 1} later`}
              className="px-1 text-gray-500 disabled:opacity-30"
            >
              ↓
            </button>
            <button
              type="button"
              onClick={() => onRemove(i)}
              disabled={segments.length === 1}
              aria-label={`Remove segment ${i + 1}`}
              className="px-1 text-red-500 disabled:opacity-30"
            >
              ✕
            </button>
          </li>
        ))}
      </ul>

      <p className="mt-2 text-xs text-gray-500">
        Pick a segment to trim it below. The strip above is the whole video, so
        you can scrub anywhere and add a piece from there.
      </p>
    </div>
  );
}

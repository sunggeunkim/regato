import { hull, isOutOfOrder, totalDuration } from "../clipSegments";

function formatTime(seconds) {
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}:${String(s).padStart(2, "0")}`;
}

/**
 * The whole clip at a glance: where each of its pieces sits in the source
 * video, and a row per piece to trim, reorder or remove.
 *
 * The strip spans the entire video rather than a window around the clip,
 * because a piece can be added from anywhere - and seeing where the pieces sit
 * relative to each other is the thing a window cannot show.
 *
 * A clip with one piece is the overwhelming majority, and this is replacing the
 * editing surface all of those already use. So it shows them only the strip and
 * a way in: no list of one row with its reorder buttons greyed out, and no
 * total, which for one piece is the duration already shown below.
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
  const several = segments.length > 1;
  const outOfOrder = isOutOfOrder(segments);

  return (
    <div className="mb-3 border border-gray-200 rounded-lg p-3">
      <div className="flex items-center justify-between gap-3 mb-2">
        <span className="text-sm font-medium text-gray-700">
          {several ? (
            <>
              {segments.length} segments
              <span className="ml-1 text-gray-400 font-normal">
                · {formatTime(totalDuration(segments))} of video kept
              </span>
            </>
          ) : (
            <>
              Segments
              <span className="ml-1 text-gray-400 font-normal">
                · a clip can be built from several parts of the video
              </span>
            </>
          )}
        </span>
        <button
          type="button"
          onClick={onAddHere}
          className="shrink-0 whitespace-nowrap text-xs px-2 py-1 rounded bg-blue-600 hover:bg-blue-500 text-white"
          title="Add the moment the playhead is on as another segment of this clip"
        >
          + Add segment
        </button>
      </div>

      {/* The whole video, with this clip's pieces marked on it. */}
      <div
        className="relative h-8 bg-gray-100 rounded cursor-pointer"
        onClick={(e) => {
          const box = e.currentTarget.getBoundingClientRect();
          onSeek(((e.clientX - box.left) / box.width) * span);
        }}
        title="Click to move the playhead. Anywhere outside a segment can be added."
      >
        {segments.map((s, i) => (
          <button
            type="button"
            key={`seg-${i}`}
            onClick={(e) => {
              e.stopPropagation();
              onSelect(i);
            }}
            aria-label={`Segment ${i + 1}, ${formatTime(s.start)} to ${formatTime(s.end)}`}
            className={`absolute top-0 h-full rounded min-w-[2px] ${
              i === activeIndex ? "bg-blue-600" : "bg-blue-400 hover:bg-blue-500"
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
        <p className="mt-2 text-xs text-red-600" role="alert">
          {error}
        </p>
      )}

      {outOfOrder && (
        <p className="mt-2 text-xs text-amber-700">
          These play out of source order, which is allowed - the clip follows the
          order below, not the order of the video.
        </p>
      )}

      {several && (
        <ul className="mt-2 space-y-1">
          {segments.map((s, i) => (
            <li
              key={`row-${i}`}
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
                title="Play this segment earlier in the clip"
                className="px-1 text-gray-500 hover:text-gray-800 disabled:opacity-30"
              >
                ↑
              </button>
              <button
                type="button"
                onClick={() => onMove(i, 1)}
                disabled={i === segments.length - 1}
                aria-label={`Move segment ${i + 1} later`}
                title="Play this segment later in the clip"
                className="px-1 text-gray-500 hover:text-gray-800 disabled:opacity-30"
              >
                ↓
              </button>
              <button
                type="button"
                onClick={() => onRemove(i)}
                aria-label={`Remove segment ${i + 1}`}
                title="Drop this segment from the clip"
                className="px-1 text-red-500 hover:text-red-700"
              >
                ✕
              </button>
            </li>
          ))}
        </ul>
      )}

      {several && (
        <p className="mt-2 text-xs text-gray-500">
          Pick a segment to trim it below. The strip above is the whole video, so
          you can scrub anywhere and add a piece from there.
        </p>
      )}
    </div>
  );
}

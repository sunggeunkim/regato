import { useState, useRef, useCallback, useEffect } from "react";

const SNAP = 0.1;
const MIN_DURATION = 1;
const HANDLE_W = 12;

function snap(v) {
  return Math.round(v / SNAP) * SNAP;
}

function formatTime(s) {
  const m = Math.floor(s / 60);
  const sec = (s % 60).toFixed(1);
  return `${m}:${sec.padStart(4, "0")}`;
}

export default function Timeline({
  duration,
  trimStart,
  trimEnd,
  currentTime,
  onTrimStartChange,
  onTrimEndChange,
  onSeek,
}) {
  const trackRef = useRef(null);
  const [dragging, setDragging] = useState(null);

  const toFraction = useCallback(
    (seconds) => (duration > 0 ? seconds / duration : 0),
    [duration],
  );

  const toSeconds = useCallback(
    (clientX) => {
      const rect = trackRef.current.getBoundingClientRect();
      const frac = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
      return snap(frac * duration);
    },
    [duration],
  );

  const handlePointerDown = useCallback(
    (handle) => (e) => {
      e.preventDefault();
      setDragging(handle);
    },
    [],
  );

  useEffect(() => {
    if (!dragging) return;

    const onMove = (e) => {
      const clientX = e.touches ? e.touches[0].clientX : e.clientX;
      const t = toSeconds(clientX);
      if (dragging === "start") {
        const clamped = Math.max(0, Math.min(t, trimEnd - MIN_DURATION));
        onTrimStartChange(snap(clamped));
      } else {
        const clamped = Math.min(duration, Math.max(t, trimStart + MIN_DURATION));
        onTrimEndChange(snap(clamped));
      }
    };

    const onUp = () => setDragging(null);

    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
    window.addEventListener("touchmove", onMove);
    window.addEventListener("touchend", onUp);
    return () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      window.removeEventListener("touchmove", onMove);
      window.removeEventListener("touchend", onUp);
    };
  }, [dragging, duration, trimStart, trimEnd, toSeconds, onTrimStartChange, onTrimEndChange]);

  const handleTrackClick = (e) => {
    if (dragging) return;
    if (e.target.dataset.handle) return;
    const t = toSeconds(e.clientX);
    onSeek(t);
  };

  const startFrac = toFraction(trimStart);
  const endFrac = toFraction(trimEnd);
  const playFrac = toFraction(currentTime);

  return (
    <div className="w-full select-none">
      <div
        ref={trackRef}
        className="relative h-10 bg-gray-200 rounded-lg cursor-pointer"
        onClick={handleTrackClick}
        role="group"
        aria-label="Timeline"
      >
        {/* Trimmed-out: before start */}
        <div
          className="absolute top-0 left-0 h-full bg-gray-300/50 rounded-l-lg pointer-events-none"
          style={{ width: `${startFrac * 100}%` }}
        />

        {/* Selected region */}
        <div
          className="absolute top-0 h-full bg-blue-100 pointer-events-none"
          style={{
            left: `${startFrac * 100}%`,
            width: `${(endFrac - startFrac) * 100}%`,
          }}
        />

        {/* Trimmed-out: after end */}
        <div
          className="absolute top-0 right-0 h-full bg-gray-300/50 rounded-r-lg pointer-events-none"
          style={{ width: `${(1 - endFrac) * 100}%` }}
        />

        {/* Start handle */}
        <div
          data-handle="start"
          className="absolute top-0 h-full bg-blue-600 rounded cursor-col-resize hover:bg-blue-700 z-10 flex items-center justify-center"
          style={{
            left: `calc(${startFrac * 100}% - ${HANDLE_W / 2}px)`,
            width: `${HANDLE_W}px`,
          }}
          onMouseDown={handlePointerDown("start")}
          onTouchStart={handlePointerDown("start")}
          role="slider"
          aria-label="Trim start handle"
          aria-valuemin={0}
          aria-valuemax={duration}
          aria-valuenow={trimStart}
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key === "ArrowRight") onTrimStartChange(snap(Math.min(trimStart + SNAP, trimEnd - MIN_DURATION)));
            if (e.key === "ArrowLeft") onTrimStartChange(snap(Math.max(trimStart - SNAP, 0)));
          }}
        >
          <div className="w-0.5 h-4 bg-white rounded-full" />
        </div>

        {/* End handle */}
        <div
          data-handle="end"
          className="absolute top-0 h-full bg-blue-600 rounded cursor-col-resize hover:bg-blue-700 z-10 flex items-center justify-center"
          style={{
            left: `calc(${endFrac * 100}% - ${HANDLE_W / 2}px)`,
            width: `${HANDLE_W}px`,
          }}
          onMouseDown={handlePointerDown("end")}
          onTouchStart={handlePointerDown("end")}
          role="slider"
          aria-label="Trim end handle"
          aria-valuemin={0}
          aria-valuemax={duration}
          aria-valuenow={trimEnd}
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key === "ArrowRight") onTrimEndChange(snap(Math.min(trimEnd + SNAP, duration)));
            if (e.key === "ArrowLeft") onTrimEndChange(snap(Math.max(trimEnd - SNAP, trimStart + MIN_DURATION)));
          }}
        >
          <div className="w-0.5 h-4 bg-white rounded-full" />
        </div>

        {/* Playhead */}
        <div
          className="absolute top-0 h-full w-0.5 bg-red-500 pointer-events-none z-20"
          style={{ left: `${playFrac * 100}%` }}
        />
      </div>

      {/* Time labels */}
      <div className="flex justify-between mt-1">
        <span className="text-xs text-gray-500 font-mono">{formatTime(0)}</span>
        <span className="text-xs text-gray-500 font-mono">{formatTime(duration)}</span>
      </div>
    </div>
  );
}

import { useState, useRef, useCallback, useEffect } from "react";
import Timeline from "./Timeline";
import ThumbnailStrip from "./ThumbnailStrip";
import { trimClip, splitClip, getSourceVideoUrl } from "../api";

function formatTimeInput(s) {
  const m = Math.floor(s / 60);
  const sec = (s % 60).toFixed(1);
  return `${m}:${sec.padStart(4, "0")}`;
}

function parseTimeInput(str) {
  const parts = str.split(":");
  if (parts.length === 2) {
    const m = parseInt(parts[0], 10) || 0;
    const s = parseFloat(parts[1]) || 0;
    return m * 60 + s;
  }
  return parseFloat(str) || 0;
}

export default function ClipEditor({ clip, onSave, onClose }) {
  const videoRef = useRef(null);
  const [trimStart, setTrimStart] = useState(0);
  const [trimEnd, setTrimEnd] = useState(clip.duration);
  const [currentTime, setCurrentTime] = useState(0);
  const [isApplying, setIsApplying] = useState(false);
  const [isSplitting, setIsSplitting] = useState(false);
  const [error, setError] = useState(null);
  const [sourceAvailable, setSourceAvailable] = useState(true);

  const clipDuration = clip.duration;
  const sourceVideoUrl = getSourceVideoUrl(clip.job_id);

  useEffect(() => {
    let cancelled = false;
    async function check() {
      try {
        const res = await fetch(sourceVideoUrl, { method: "HEAD" });
        if (!cancelled && !res.ok) setSourceAvailable(false);
      } catch {
        if (!cancelled) setSourceAvailable(false);
      }
    }
    check();
    return () => { cancelled = true; };
  }, [sourceVideoUrl]);

  const handleTimeUpdate = useCallback(() => {
    const video = videoRef.current;
    if (!video) return;
    const relTime = video.currentTime - clip.start_time;
    setCurrentTime(Math.max(0, Math.min(relTime, clipDuration)));
  }, [clip.start_time, clipDuration]);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    const onUpdate = () => {
      const relTime = video.currentTime - clip.start_time;
      if (relTime > trimEnd) {
        video.pause();
        video.currentTime = clip.start_time + trimEnd;
      }
    };
    video.addEventListener("timeupdate", onUpdate);
    return () => video.removeEventListener("timeupdate", onUpdate);
  }, [clip.start_time, trimEnd]);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    const onLoaded = () => {
      video.currentTime = clip.start_time;
    };
    video.addEventListener("loadedmetadata", onLoaded);
    return () => video.removeEventListener("loadedmetadata", onLoaded);
  }, [clip.start_time]);

  const handleSeek = useCallback(
    (t) => {
      const video = videoRef.current;
      if (!video) return;
      video.currentTime = clip.start_time + t;
      setCurrentTime(t);
    },
    [clip.start_time],
  );

  const handlePreview = () => {
    const video = videoRef.current;
    if (!video) return;
    video.currentTime = clip.start_time + trimStart;
    video.play();
  };

  const handleReset = () => {
    setTrimStart(0);
    setTrimEnd(clipDuration);
    setError(null);
  };

  const handleApplyTrim = async () => {
    setIsApplying(true);
    setError(null);
    try {
      const newStart = clip.start_time + trimStart;
      const newEnd = clip.start_time + trimEnd;
      await trimClip(clip.id, newStart, newEnd);
      onSave();
    } catch (err) {
      setError(err.message || "Failed to apply trim");
    } finally {
      setIsApplying(false);
    }
  };

  const handleSplit = async () => {
    const splitTime = clip.start_time + currentTime;
    if (currentTime < 0.5 || currentTime > clipDuration - 0.5) {
      setError("Split point must be at least 0.5s from either edge");
      return;
    }
    if (!confirm(`Split clip into two parts at ${formatTimeInput(currentTime)}?`)) return;
    setIsSplitting(true);
    setError(null);
    try {
      await splitClip(clip.id, splitTime);
      onSave();
    } catch (err) {
      setError(err.message || "Failed to split clip");
    } finally {
      setIsSplitting(false);
    }
  };

  const handleStartInput = (e) => {
    const val = parseTimeInput(e.target.value);
    if (val >= 0 && val < trimEnd - 1) {
      setTrimStart(Math.round(val * 10) / 10);
    }
  };

  const handleEndInput = (e) => {
    const val = parseTimeInput(e.target.value);
    if (val > trimStart + 1 && val <= clipDuration) {
      setTrimEnd(Math.round(val * 10) / 10);
    }
  };

  if (!sourceAvailable) {
    return (
      <div className="bg-white border border-gray-200 rounded-lg p-4 mt-2">
        <div className="flex items-center justify-between mb-3">
          <h4 className="text-sm font-medium text-gray-700">Clip Editor</h4>
          <button onClick={onClose} className="text-sm text-gray-400 hover:text-gray-600">Close</button>
        </div>
        <p className="text-sm text-yellow-700 bg-yellow-50 border border-yellow-200 rounded p-3">
          Source video not available. Clip editing requires the original video file.
        </p>
      </div>
    );
  }

  const trimmedDuration = trimEnd - trimStart;
  const hasChanges = trimStart !== 0 || trimEnd !== clipDuration;

  return (
    <div className="bg-white border border-gray-200 rounded-lg p-4 mt-2">
      <div className="flex items-center justify-between mb-3">
        <h4 className="text-sm font-medium text-gray-700">Clip Editor</h4>
        <button onClick={onClose} className="text-sm text-gray-400 hover:text-gray-600">Close</button>
      </div>

      <div className="bg-black rounded-lg overflow-hidden mb-3">
        <video
          ref={videoRef}
          src={`${sourceVideoUrl}#t=${clip.start_time},${clip.end_time}`}
          controls
          preload="metadata"
          onTimeUpdate={handleTimeUpdate}
          className="w-full max-h-80 object-contain"
        />
      </div>

      <div className="mb-3">
        <ThumbnailStrip
          jobId={clip.job_id}
          startTime={clip.start_time}
          endTime={clip.end_time}
          trimStart={trimStart}
          trimEnd={trimEnd}
          count={12}
        />
      </div>

      <div className="mb-3">
        <Timeline
          duration={clipDuration}
          trimStart={trimStart}
          trimEnd={trimEnd}
          currentTime={currentTime}
          onTrimStartChange={setTrimStart}
          onTrimEndChange={setTrimEnd}
          onSeek={handleSeek}
        />
      </div>

      <div className="flex items-center gap-4 mb-4 text-sm">
        <label className="flex items-center gap-1">
          <span className="text-gray-500">Start:</span>
          <input
            type="text"
            value={formatTimeInput(trimStart)}
            onChange={handleStartInput}
            className="w-24 text-sm font-mono bg-white border border-gray-300 rounded px-2 py-1 text-gray-900 focus:outline-none focus:border-blue-500"
          />
        </label>
        <label className="flex items-center gap-1">
          <span className="text-gray-500">End:</span>
          <input
            type="text"
            value={formatTimeInput(trimEnd)}
            onChange={handleEndInput}
            className="w-24 text-sm font-mono bg-white border border-gray-300 rounded px-2 py-1 text-gray-900 focus:outline-none focus:border-blue-500"
          />
        </label>
        <span className="text-gray-500">
          Duration: <span className="font-mono">{formatTimeInput(trimmedDuration)}</span>
        </span>
      </div>

      {error && (
        <div className="mb-3 p-2 bg-red-50 border border-red-200 rounded text-sm text-red-700">
          {error}
        </div>
      )}

      <div className="flex items-center gap-3">
        <button
          onClick={handlePreview}
          className="text-sm text-blue-600 hover:text-blue-700"
        >
          Preview
        </button>
        <button
          onClick={handleSplit}
          disabled={isSplitting}
          className="text-sm text-purple-600 hover:text-purple-700 disabled:opacity-50"
        >
          {isSplitting ? "Splitting..." : "Split at playhead"}
        </button>
        <button
          onClick={handleReset}
          disabled={!hasChanges}
          className="text-sm text-gray-500 hover:text-gray-700 disabled:opacity-30"
        >
          Reset
        </button>
        <button
          onClick={handleApplyTrim}
          disabled={isApplying || !hasChanges}
          className="bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white text-sm font-medium px-4 py-2 rounded-lg transition-colors"
        >
          {isApplying ? "Processing..." : "Apply trim"}
        </button>
      </div>
    </div>
  );
}

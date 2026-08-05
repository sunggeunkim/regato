import { useState, useCallback } from "react";
import { useNavigate } from "react-router-dom";
import ClipPicker from "./ClipPicker";
import { mergeClips } from "../api";

/**
 * Panel for building a clip merge: reorder clips, set transitions, and submit.
 *
 * Props:
 *  - initialClips: array of clip objects to start with
 *  - projectId: optional project ID
 *  - onClose: callback to close the builder
 */

const TRANSITIONS = [
  { value: "none", label: "Cut (no transition)" },
  { value: "fade", label: "Fade" },
  { value: "dissolve", label: "Dissolve" },
];

export default function MergeBuilder({ initialClips = [], projectId, onClose }) {
  const navigate = useNavigate();
  const [clips, setClips] = useState(initialClips);
  const [title, setTitle] = useState(
    initialClips.length > 0
      ? `${initialClips[0].title} + ${initialClips.length - 1} more`
      : "Merged clip",
  );
  const [transition, setTransition] = useState("none");
  const [transitionDuration, setTransitionDuration] = useState(0.5);
  const [platforms, setPlatforms] = useState(["universal"]);
  const [showPicker, setShowPicker] = useState(false);
  const [isMerging, setIsMerging] = useState(false);
  const [error, setError] = useState(null);
  const [dragIdx, setDragIdx] = useState(null);

  const excludeIds = new Set(clips.map((c) => c.id));

  const handleAddClips = useCallback((newClips) => {
    setClips((prev) => [...prev, ...newClips]);
  }, []);

  const handleRemoveClip = (idx) => {
    setClips((prev) => prev.filter((_, i) => i !== idx));
  };

  const handleDragStart = (idx) => {
    setDragIdx(idx);
  };

  const handleDragOver = (e, idx) => {
    e.preventDefault();
    if (dragIdx === null || dragIdx === idx) return;
    setClips((prev) => {
      const next = [...prev];
      const [moved] = next.splice(dragIdx, 1);
      next.splice(idx, 0, moved);
      return next;
    });
    setDragIdx(idx);
  };

  const handleDragEnd = () => {
    setDragIdx(null);
  };

  const togglePlatform = (p) => {
    setPlatforms((prev) =>
      prev.includes(p) ? prev.filter((x) => x !== p) : [...prev, p],
    );
  };

  const handleMerge = async () => {
    if (clips.length < 2) {
      setError("Select at least 2 clips to merge");
      return;
    }
    if (platforms.length === 0) {
      setError("Select at least one platform");
      return;
    }
    setIsMerging(true);
    setError(null);
    try {
      const data = await mergeClips({
        clip_ids: clips.map((c) => c.id),
        title,
        transition,
        transition_duration: transition !== "none" ? transitionDuration : undefined,
        platforms,
        project_id: projectId || undefined,
      });
      if (data.job_id) {
        navigate(`/jobs/${data.job_id}`);
      }
    } catch (err) {
      setError(err.message || "Merge failed");
    } finally {
      setIsMerging(false);
    }
  };

  const totalDuration = clips.reduce((sum, c) => sum + (c.duration || 0), 0);

  const formatTime = (s) => {
    const m = Math.floor(s / 60);
    const sec = Math.floor(s % 60);
    return `${m}:${sec.toString().padStart(2, "0")}`;
  };

  return (
    <div className="bg-white border border-purple-200 rounded-lg p-4">
      <div className="flex items-center justify-between mb-4">
        <h3 className="text-lg font-semibold text-gray-900">Merge Clips</h3>
        <button onClick={onClose} className="text-sm text-gray-400 hover:text-gray-600">Close</button>
      </div>

      {/* Title */}
      <div className="mb-4">
        <label className="block text-sm text-gray-600 mb-1">Title</label>
        <input
          type="text"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          className="w-full bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 focus:outline-none focus:border-purple-500"
        />
      </div>

      {/* Clip sequence */}
      <div className="mb-4">
        <label className="block text-sm text-gray-600 mb-2">
          Clip sequence ({clips.length} clips, {formatTime(totalDuration)} total)
        </label>
        <div className="space-y-2">
          {clips.map((clip, idx) => (
            <div
              key={clip.id}
              draggable
              onDragStart={() => handleDragStart(idx)}
              onDragOver={(e) => handleDragOver(e, idx)}
              onDragEnd={handleDragEnd}
              className={`flex items-center gap-3 p-2 rounded-lg border transition-colors cursor-grab active:cursor-grabbing ${
                dragIdx === idx
                  ? "border-purple-400 bg-purple-50"
                  : "border-gray-200 hover:border-gray-300"
              }`}
            >
              <span className="text-xs text-gray-400 w-5 text-center">{idx + 1}</span>
              {(clip.poster_url || clip.preview_url) && (
                <div className="w-12 h-8 bg-black rounded overflow-hidden flex-shrink-0">
                  {/* A row in the running order is a picture of a clip, not a
                      player - nobody presses play here. A clip with a poster
                      shows it; one without falls back to the video's first
                      frame, which is what `metadata` costs a whole clip to get. */}
                  {clip.poster_url ? (
                    <img
                      src={clip.poster_url}
                      alt=""
                      loading="lazy"
                      decoding="async"
                      className="w-full h-full object-cover"
                    />
                  ) : (
                    <video src={clip.preview_url} preload="metadata" className="w-full h-full object-cover" />
                  )}
                </div>
              )}
              <div className="flex-1 min-w-0">
                <p className="text-sm text-gray-900 truncate">{clip.title}</p>
                <p className="text-xs text-gray-400">{Math.round(clip.duration)}s</p>
              </div>
              <button
                onClick={() => handleRemoveClip(idx)}
                className="text-xs text-red-500 hover:text-red-600 flex-shrink-0"
              >
                Remove
              </button>
            </div>
          ))}

          {/* Add more button */}
          <button
            onClick={() => setShowPicker(true)}
            className="w-full p-3 border-2 border-dashed border-purple-300 rounded-lg text-sm text-purple-600 hover:border-purple-400 hover:bg-purple-50 transition-colors"
          >
            + Add clips
          </button>
        </div>
      </div>

      {/* Transition */}
      <div className="mb-4">
        <label className="block text-sm text-gray-600 mb-1">Transition between clips</label>
        <div className="flex items-center gap-3">
          <select
            value={transition}
            onChange={(e) => setTransition(e.target.value)}
            className="text-sm bg-white border border-gray-300 rounded-lg px-3 py-2 text-gray-700 focus:outline-none focus:border-purple-500"
          >
            {TRANSITIONS.map((t) => (
              <option key={t.value} value={t.value}>{t.label}</option>
            ))}
          </select>
          {transition !== "none" && (
            <label className="flex items-center gap-2 text-sm text-gray-600">
              Duration:
              <input
                type="number"
                value={transitionDuration}
                onChange={(e) => setTransitionDuration(parseFloat(e.target.value) || 0.5)}
                min={0.1}
                max={3.0}
                step={0.1}
                className="w-16 bg-white border border-gray-300 rounded px-2 py-1 text-sm text-gray-900 focus:outline-none focus:border-purple-500"
              />
              s
            </label>
          )}
        </div>
      </div>

      {/* Platforms */}
      <div className="mb-4">
        <label className="block text-sm text-gray-600 mb-2">Export platforms</label>
        <div className="flex gap-2">
          {["instagram", "youtube", "tiktok", "universal"].map((p) => (
            <button
              key={p}
              type="button"
              onClick={() => togglePlatform(p)}
              className={`text-sm px-3 py-1.5 rounded-full transition-colors capitalize ${
                platforms.includes(p)
                  ? "bg-purple-600 text-white"
                  : "bg-gray-200 text-gray-600 hover:bg-gray-300"
              }`}
            >
              {p}
            </button>
          ))}
        </div>
      </div>

      {/* Error */}
      {error && (
        <div className="mb-4 p-2 bg-red-50 border border-red-200 rounded text-sm text-red-700">
          {error}
        </div>
      )}

      {/* Actions */}
      <div className="flex items-center gap-3">
        <button
          onClick={handleMerge}
          disabled={isMerging || clips.length < 2}
          className="bg-purple-600 hover:bg-purple-700 disabled:opacity-50 text-white text-sm font-medium px-6 py-2 rounded-lg transition-colors"
        >
          {isMerging ? "Merging..." : `Merge ${clips.length} clips`}
        </button>
        <button onClick={onClose} className="text-sm text-gray-500 hover:text-gray-700">
          Cancel
        </button>
      </div>

      {/* Clip Picker Modal */}
      {showPicker && (
        <ClipPicker
          onAdd={handleAddClips}
          onClose={() => setShowPicker(false)}
          excludeIds={excludeIds}
        />
      )}
    </div>
  );
}

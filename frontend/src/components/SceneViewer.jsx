import { useState, useEffect, useCallback } from "react";
import { getScenes, detectScenes } from "../api";

export default function SceneViewer({ jobId, onScenesSelected }) {
  const [scenes, setScenes] = useState([]);
  const [selectedIndices, setSelectedIndices] = useState(new Set());
  const [loading, setLoading] = useState(false);
  const [detecting, setDetecting] = useState(false);
  const [method, setMethod] = useState("adaptive");
  const [error, setError] = useState(null);

  const fetchScenes = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await getScenes(jobId);
      setScenes(data.scenes || []);
    } catch {
      // No scenes detected yet, that's OK
      setScenes([]);
    } finally {
      setLoading(false);
    }
  }, [jobId]);

  useEffect(() => {
    fetchScenes();
  }, [fetchScenes]);

  useEffect(() => {
    if (onScenesSelected) {
      const selected = scenes.filter((_, i) => selectedIndices.has(i));
      onScenesSelected(selected);
    }
  }, [selectedIndices, scenes, onScenesSelected]);

  const handleDetect = async () => {
    setDetecting(true);
    setError(null);
    try {
      const data = await detectScenes(jobId, { method });
      setScenes(data.scenes || []);
      // Select all by default
      setSelectedIndices(new Set((data.scenes || []).map((_, i) => i)));
    } catch (err) {
      setError(err.message || "Scene detection failed");
    } finally {
      setDetecting(false);
    }
  };

  const toggleScene = (index) => {
    setSelectedIndices((prev) => {
      const next = new Set(prev);
      if (next.has(index)) next.delete(index);
      else next.add(index);
      return next;
    });
  };

  const selectAll = () => {
    if (selectedIndices.size === scenes.length) {
      setSelectedIndices(new Set());
    } else {
      setSelectedIndices(new Set(scenes.map((_, i) => i)));
    }
  };

  const formatTime = (seconds) => {
    const m = Math.floor(seconds / 60);
    const s = Math.floor(seconds % 60);
    return `${m}:${s.toString().padStart(2, "0")}`;
  };

  if (loading) {
    return <p className="text-sm text-gray-400">Loading scenes...</p>;
  }

  return (
    <div className="space-y-4">
      {/* Detection controls */}
      <div className="flex items-center gap-3">
        <select
          value={method}
          onChange={(e) => setMethod(e.target.value)}
          className="text-sm bg-white border border-gray-300 rounded px-2 py-1.5 text-gray-700 focus:outline-none focus:border-teal-500"
        >
          <option value="adaptive">Adaptive detection</option>
          <option value="content">Content detection</option>
        </select>
        <button
          onClick={handleDetect}
          disabled={detecting}
          className="bg-teal-600 hover:bg-teal-700 disabled:opacity-50 text-white text-sm px-4 py-1.5 rounded transition-colors"
        >
          {detecting ? "Detecting..." : scenes.length > 0 ? "Re-detect" : "Detect Scenes"}
        </button>
      </div>

      {error && (
        <p className="text-sm text-red-600">{error}</p>
      )}

      {/* Scene grid */}
      {scenes.length > 0 && (
        <>
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={selectAll}
              className="text-sm text-teal-600 hover:text-teal-700"
            >
              {selectedIndices.size === scenes.length ? "Deselect all" : "Select all"}
            </button>
            <span className="text-xs text-gray-400">
              {selectedIndices.size} of {scenes.length} scenes selected
            </span>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3">
            {scenes.map((scene, index) => (
              <div
                key={index}
                onClick={() => toggleScene(index)}
                className={`relative border-2 rounded-lg overflow-hidden cursor-pointer transition-colors ${
                  selectedIndices.has(index)
                    ? "border-teal-500 bg-teal-50"
                    : "border-gray-200 hover:border-gray-300"
                }`}
              >
                {/* Thumbnail */}
                {scene.thumbnail_url ? (
                  <img
                    src={scene.thumbnail_url}
                    alt={`Scene ${index + 1}`}
                    className="w-full h-24 object-cover"
                  />
                ) : (
                  <div className="w-full h-24 bg-gray-100 flex items-center justify-center">
                    <span className="text-gray-400 text-xs">No thumbnail</span>
                  </div>
                )}

                {/* Selection indicator */}
                <div className="absolute top-1 right-1">
                  <div className={`w-5 h-5 rounded-full border-2 flex items-center justify-center ${
                    selectedIndices.has(index)
                      ? "bg-teal-500 border-teal-500"
                      : "bg-white/80 border-gray-300"
                  }`}>
                    {selectedIndices.has(index) && (
                      <svg className="w-3 h-3 text-white" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={3}>
                        <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
                      </svg>
                    )}
                  </div>
                </div>

                {/* Scene info */}
                <div className="p-2">
                  <p className="text-xs font-medium text-gray-700">Scene {index + 1}</p>
                  <p className="text-xs text-gray-400">
                    {formatTime(scene.start_time)} - {formatTime(scene.end_time)}
                    <span className="ml-1">
                      ({Math.round(scene.end_time - scene.start_time)}s)
                    </span>
                  </p>
                </div>
              </div>
            ))}
          </div>
        </>
      )}

      {scenes.length === 0 && !detecting && (
        <p className="text-sm text-gray-400">
          No scenes detected yet. Click "Detect Scenes" to analyze the video.
        </p>
      )}
    </div>
  );
}

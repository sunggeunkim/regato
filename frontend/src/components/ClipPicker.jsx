import { useState, useEffect, useCallback } from "react";
import { searchClips } from "../api";

/**
 * Modal for searching and selecting clips to add to a merge.
 *
 * Props:
 *  - onAdd(clips): called with array of selected clip objects
 *  - onClose: close the modal
 *  - excludeIds: Set of clip IDs already in the merge builder
 */
export default function ClipPicker({ onAdd, onClose, excludeIds = new Set() }) {
  const [clips, setClips] = useState([]);
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState(new Set());
  const [loading, setLoading] = useState(false);

  const fetchClips = useCallback(async () => {
    setLoading(true);
    try {
      const data = await searchClips({ search: search || undefined, perPage: 50 });
      setClips(data.clips || []);
    } catch {
      setClips([]);
    } finally {
      setLoading(false);
    }
  }, [search]);

  useEffect(() => {
    const timer = setTimeout(fetchClips, 300);
    return () => clearTimeout(timer);
  }, [fetchClips]);

  const toggleClip = (clipId) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(clipId)) next.delete(clipId);
      else next.add(clipId);
      return next;
    });
  };

  const handleAdd = () => {
    const selectedClips = clips.filter((c) => selected.has(c.id));
    onAdd(selectedClips);
    onClose();
  };

  const formatTime = (s) => {
    const m = Math.floor(s / 60);
    const sec = Math.floor(s % 60);
    return `${m}:${sec.toString().padStart(2, "0")}`;
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50">
      <div className="bg-white rounded-lg shadow-xl w-full max-w-2xl max-h-[80vh] flex flex-col">
        {/* Header */}
        <div className="flex items-center justify-between p-4 border-b border-gray-200">
          <h3 className="text-lg font-semibold text-gray-900">Add Clips</h3>
          <button onClick={onClose} className="text-gray-400 hover:text-gray-600 text-sm">Close</button>
        </div>

        {/* Search */}
        <div className="p-4 border-b border-gray-200">
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search clips by title..."
            className="w-full bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 placeholder-gray-400 focus:outline-none focus:border-purple-500"
          />
        </div>

        {/* Clip list */}
        <div className="flex-1 overflow-y-auto p-4 space-y-2">
          {loading && <p className="text-sm text-gray-400">Loading...</p>}
          {!loading && clips.length === 0 && (
            <p className="text-sm text-gray-400">No clips found.</p>
          )}
          {clips.map((clip) => {
            const alreadyAdded = excludeIds.has(clip.id);
            const isSelected = selected.has(clip.id);
            return (
              <div
                key={clip.id}
                onClick={() => !alreadyAdded && toggleClip(clip.id)}
                className={`flex items-center gap-3 p-3 rounded-lg border cursor-pointer transition-colors ${
                  alreadyAdded
                    ? "border-gray-200 bg-gray-50 opacity-50 cursor-not-allowed"
                    : isSelected
                      ? "border-purple-500 bg-purple-50"
                      : "border-gray-200 hover:border-purple-300 hover:bg-purple-50/30"
                }`}
              >
                <input
                  type="checkbox"
                  checked={isSelected}
                  disabled={alreadyAdded}
                  onChange={() => {}}
                  className="rounded border-gray-300 text-purple-600 focus:ring-purple-500"
                />
                {(clip.poster_url || clip.preview_url) && (
                  <div className="w-16 h-10 bg-black rounded overflow-hidden flex-shrink-0">
                    {/* A row in the picker is a picture of a clip, not a player.
                        A clip with a poster shows it; one without falls back to
                        the video's first frame, which is what `metadata` costs a
                        whole clip to get. */}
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
                  <p className="text-sm font-medium text-gray-900 truncate">{clip.title}</p>
                  <p className="text-xs text-gray-400">
                    {formatTime(clip.start_time)} - {formatTime(clip.end_time)} ({Math.round(clip.duration)}s)
                    {alreadyAdded && <span className="ml-1 text-purple-500">Already added</span>}
                  </p>
                </div>
                <span className="text-xs text-blue-600 bg-blue-50 px-2 py-0.5 rounded">
                  {clip.virality_score}/10
                </span>
              </div>
            );
          })}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between p-4 border-t border-gray-200">
          <span className="text-sm text-gray-500">
            {selected.size} clip{selected.size !== 1 ? "s" : ""} selected
          </span>
          <div className="flex gap-2">
            <button onClick={onClose} className="text-sm text-gray-500 hover:text-gray-700 px-3 py-1.5">
              Cancel
            </button>
            <button
              onClick={handleAdd}
              disabled={selected.size === 0}
              className="bg-purple-600 hover:bg-purple-700 disabled:opacity-50 text-white text-sm font-medium px-4 py-1.5 rounded-lg transition-colors"
            >
              Add {selected.size > 0 ? `(${selected.size})` : ""}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

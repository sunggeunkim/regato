import { useState } from "react";
import ClipCard from "./ClipCard";
import { getBatchDownloadUrl } from "../api";

export default function ClipList({ clips, jobId }) {
  const [selectedIndices, setSelectedIndices] = useState(new Set());

  const toggleSelect = (index) => {
    setSelectedIndices((prev) => {
      const next = new Set(prev);
      if (next.has(index)) next.delete(index);
      else next.add(index);
      return next;
    });
  };

  const selectAll = () => {
    if (selectedIndices.size === clips.length) {
      setSelectedIndices(new Set());
    } else {
      setSelectedIndices(new Set(clips.map((c) => c.index)));
    }
  };

  const allPlatforms = [...new Set(clips.flatMap((c) => c.exports.map((e) => e.platform)))];
  const isUniversalOnly = allPlatforms.length === 1 && allPlatforms[0] === "universal";

  return (
    <div className="mt-8">
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-2xl font-bold text-gray-900">
          Generated Clips ({clips.length})
          {isUniversalOnly && (
            <span className="ml-2 text-sm font-normal text-green-600 bg-green-50 px-2 py-0.5 rounded">
              Universal export
            </span>
          )}
        </h2>
        {clips.length > 0 && (
          <div className="flex items-center gap-2">
            <a
              href={getBatchDownloadUrl(jobId)}
              className="bg-blue-600 hover:bg-blue-700 text-white text-sm px-3 py-1.5 rounded transition-colors"
            >
              Download All
            </a>
            {!isUniversalOnly && allPlatforms.map((p) => (
              <a
                key={p}
                href={getBatchDownloadUrl(jobId, { platforms: [p] })}
                className="bg-gray-100 hover:bg-gray-200 text-gray-700 text-sm px-3 py-1.5 rounded transition-colors capitalize"
              >
                {p}
              </a>
            ))}
          </div>
        )}
      </div>

      {clips.length > 1 && (
        <div className="flex items-center gap-3 mb-3">
          <button
            type="button"
            onClick={selectAll}
            className="text-sm text-blue-600 hover:text-blue-700"
          >
            {selectedIndices.size === clips.length ? "Deselect all" : "Select all"}
          </button>
          {selectedIndices.size > 0 && (
            <a
              href={getBatchDownloadUrl(jobId, { clipIndices: [...selectedIndices] })}
              className="bg-blue-600 hover:bg-blue-700 text-white text-sm px-3 py-1.5 rounded transition-colors"
            >
              Download Selected ({selectedIndices.size})
            </a>
          )}
        </div>
      )}

      <div className="space-y-6">
        {clips.map((clip) => (
          <ClipCard
            key={clip.index}
            clip={clip}
            jobId={jobId}
            selectable={clips.length > 1}
            selected={selectedIndices.has(clip.index)}
            onToggleSelect={() => toggleSelect(clip.index)}
          />
        ))}
      </div>
    </div>
  );
}

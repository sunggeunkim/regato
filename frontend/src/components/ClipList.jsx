import { useState } from "react";
import ClipCard from "./ClipCard";
import MergeBuilder from "./MergeBuilder";
import { deleteClips, getBatchDownloadUrl } from "../api";

// `clips` is every clip of the job: the count, "Select all" and the batch
// actions cover all of them. `listedClips` is the ones drawn here, which leaves
// out a clip a link has pinned at the top of the page. The selection is owned
// by the page, because that pinned card sits outside this list and still has to
// take part in the same Download / Delete / Merge Selected.
export default function ClipList({
  clips,
  listedClips = clips,
  jobId,
  onClipUpdated,
  selectedIndices,
  onSelectionChange: setSelectedIndices,
}) {
  const [showMerge, setShowMerge] = useState(false);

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

  const selectedClips = clips.filter((c) => selectedIndices.has(c.index));

  const handleOpenMerge = () => {
    setShowMerge(true);
  };

  const handleCloseMerge = () => {
    setShowMerge(false);
  };

  const handleDeleteSelected = async () => {
    const count = selectedIndices.size;
    if (!confirm(`Delete ${count} clip${count !== 1 ? "s" : ""}? This cannot be undone.`)) return;
    const idsToDelete = clips.filter((c) => selectedIndices.has(c.index)).map((c) => c.id);
    await deleteClips(idsToDelete);
    setSelectedIndices(new Set());
    onClipUpdated();
  };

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
            <>
              <a
                href={getBatchDownloadUrl(jobId, { clipIndices: [...selectedIndices] })}
                className="bg-blue-600 hover:bg-blue-700 text-white text-sm px-3 py-1.5 rounded transition-colors"
              >
                Download Selected ({selectedIndices.size})
              </a>
              <button
                type="button"
                onClick={handleDeleteSelected}
                className="bg-red-600 hover:bg-red-700 text-white text-sm px-3 py-1.5 rounded transition-colors"
              >
                Delete Selected ({selectedIndices.size})
              </button>
            </>
          )}
          {selectedIndices.size >= 2 && (
            <button
              type="button"
              onClick={handleOpenMerge}
              className="bg-purple-600 hover:bg-purple-700 text-white text-sm px-3 py-1.5 rounded transition-colors"
            >
              Merge Selected ({selectedIndices.size})
            </button>
          )}
        </div>
      )}

      {/* Merge Builder */}
      {showMerge && (
        <div className="mb-6">
          <MergeBuilder
            initialClips={selectedClips}
            onClose={handleCloseMerge}
          />
        </div>
      )}

      <div className="space-y-6">
        {listedClips.map((clip) => (
          <ClipCard
            key={clip.index}
            clip={clip}
            jobId={jobId}
            selectable={clips.length > 1}
            selected={selectedIndices.has(clip.index)}
            onToggleSelect={() => toggleSelect(clip.index)}
            onClipUpdated={onClipUpdated}
            showCopyLink
          />
        ))}
      </div>
    </div>
  );
}

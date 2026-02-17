import { useState } from "react";
import VideoPreview from "./VideoPreview";
import CaptionSuggestion from "./CaptionSuggestion";
import UnifiedClipEditor from "./UnifiedClipEditor";
import { updateClip } from "../api";

const PLATFORM_UPLOAD_URLS = {
  instagram: "https://www.instagram.com/",
  youtube: "https://www.youtube.com/upload",
  tiktok: "https://www.tiktok.com/upload",
};

const PLATFORM_LABELS = {
  instagram: "Instagram",
  youtube: "YouTube",
  tiktok: "TikTok",
  universal: "Universal",
};

const PLATFORM_POST_STYLES = {
  instagram:
    "bg-gradient-to-r from-purple-500 to-pink-500 hover:from-purple-600 hover:to-pink-600 text-white",
  youtube: "bg-red-600 hover:bg-red-700 text-white",
  tiktok: "bg-gray-900 hover:bg-black text-white",
};

export default function ClipCard({ clip, jobId, selectable, selected, onToggleSelect, onClipUpdated }) {
  const [copiedPlatform, setCopiedPlatform] = useState(null);
  const [editing, setEditing] = useState(false);
  const [editTitle, setEditTitle] = useState(clip.title);
  const [editDesc, setEditDesc] = useState(clip.description);
  const [showCaption, setShowCaption] = useState(false);
  const [showUnifiedEditor, setShowUnifiedEditor] = useState(false);

  const formatTime = (seconds) => {
    const m = Math.floor(seconds / 60);
    const s = Math.floor(seconds % 60);
    return `${m}:${s.toString().padStart(2, "0")}`;
  };

  const handlePost = async (platform) => {
    const caption = `${clip.title}\n\n${clip.description}`;
    try {
      await navigator.clipboard.writeText(caption);
      setCopiedPlatform(platform);
      setTimeout(() => setCopiedPlatform(null), 2000);
    } catch {
      // Clipboard API may fail in non-secure contexts; proceed anyway
    }
    window.open(PLATFORM_UPLOAD_URLS[platform], "_blank");
  };

  const handleSaveEdit = async () => {
    if (clip.id) {
      await updateClip(clip.id, { title: editTitle, description: editDesc });
    }
    clip.title = editTitle;
    clip.description = editDesc;
    setEditing(false);
  };

  const handleEditorSave = () => {
    setShowUnifiedEditor(false);
    if (onClipUpdated) onClipUpdated();
  };

  return (
    <div className="bg-white border border-gray-200 rounded-lg overflow-hidden">
      <div className="flex flex-col md:flex-row">
        {/* Checkbox for selection mode */}
        {selectable && (
          <div className="flex items-center px-3 pt-3 md:pt-0 md:pl-3">
            <input
              type="checkbox"
              checked={selected}
              onChange={onToggleSelect}
              className="rounded border-gray-300 text-blue-600 focus:ring-blue-500"
            />
          </div>
        )}

        {/* Video Preview */}
        <div className="md:w-64 flex-shrink-0">
          <VideoPreview src={clip.preview_url} />
        </div>

        {/* Clip Info */}
        <div className="flex-1 p-4">
          <div className="flex items-start justify-between">
            {editing ? (
              <div className="flex-1 space-y-2 mr-2">
                <input
                  value={editTitle}
                  onChange={(e) => setEditTitle(e.target.value)}
                  className="w-full text-sm bg-white border border-gray-300 rounded px-2 py-1 text-gray-900 focus:outline-none focus:border-blue-500"
                />
                <textarea
                  value={editDesc}
                  onChange={(e) => setEditDesc(e.target.value)}
                  rows={2}
                  className="w-full text-xs bg-white border border-gray-300 rounded px-2 py-1 text-gray-900 focus:outline-none focus:border-blue-500 resize-y"
                />
                <div className="flex gap-2">
                  <button onClick={handleSaveEdit} className="text-xs text-blue-600 hover:text-blue-700">Save</button>
                  <button onClick={() => setEditing(false)} className="text-xs text-gray-400 hover:text-gray-600">Cancel</button>
                </div>
              </div>
            ) : (
              <div>
                <h3
                  className="text-lg font-semibold text-gray-900 cursor-pointer hover:text-gray-600"
                  onClick={() => setEditing(true)}
                  title="Click to edit"
                >
                  {clip.title}
                </h3>
                <p className="text-sm text-gray-500 mt-1">{clip.description}</p>
              </div>
            )}
            <span className="bg-blue-50 text-blue-600 text-sm font-medium px-2 py-1 rounded">
              {clip.virality_score}/10
            </span>
          </div>

          <p className="text-xs text-gray-400 mt-2">
            {formatTime(clip.start_time)} - {formatTime(clip.end_time)} (
            {Math.round(clip.duration)}s)
          </p>

          <p className="text-xs text-gray-400 mt-1 italic">{clip.reasoning}</p>

          {/* Download & Post buttons */}
          <div className="flex flex-wrap gap-2 mt-4">
            {clip.exports.map((exp) => {
              const isUniversal = exp.platform === "universal";
              return (
                <div key={exp.platform} className="flex items-center gap-1">
                  <a
                    href={exp.download_url}
                    download
                    className={`text-sm px-3 py-1.5 rounded transition-colors ${
                      isUniversal
                        ? "bg-green-100 hover:bg-green-200 text-green-800 font-medium"
                        : "bg-gray-100 hover:bg-gray-200 text-gray-700"
                    }`}
                  >
                    {isUniversal ? "Download" : (PLATFORM_LABELS[exp.platform] || exp.platform)}
                  </a>
                  {isUniversal ? (
                    Object.entries(PLATFORM_UPLOAD_URLS).map(([platform]) => (
                      <button
                        key={platform}
                        type="button"
                        onClick={() => handlePost(platform)}
                        className={`text-sm px-3 py-1.5 rounded transition-colors ${PLATFORM_POST_STYLES[platform]}`}
                      >
                        {copiedPlatform === platform ? "Copied!" : PLATFORM_LABELS[platform]}
                      </button>
                    ))
                  ) : (
                    <button
                      type="button"
                      onClick={() => handlePost(exp.platform)}
                      className={`text-sm px-3 py-1.5 rounded transition-colors ${PLATFORM_POST_STYLES[exp.platform] || "bg-blue-600 hover:bg-blue-700 text-white"}`}
                    >
                      {copiedPlatform === exp.platform ? "Copied!" : "Post"}
                    </button>
                  )}
                </div>
              );
            })}
            {/* Captioned video download button */}
            <a
              href={`/api/clips/${jobId}/clip_${String(clip.index + 1).padStart(3, '0')}_captioned.mp4`}
              download
              className="bg-purple-50 hover:bg-purple-100 text-purple-700 text-sm px-3 py-1.5 rounded transition-colors border border-purple-200"
              title="Download video with burned-in captions"
            >
              🎬 With Captions
            </a>
            {/* Subtitle download button */}
            <a
              href={`/api/clips/${clip.id}/subtitle?format=srt`}
              download
              className="bg-yellow-50 hover:bg-yellow-100 text-yellow-700 text-sm px-3 py-1.5 rounded transition-colors border border-yellow-200"
              title="Download subtitle file (SRT)"
            >
              📝 Subtitle File
            </a>
          </div>

          {/* Edit clip & Caption tools */}
          <div className="mt-3 flex items-center gap-3 flex-wrap">
            <button
              onClick={() => setShowUnifiedEditor(!showUnifiedEditor)}
              className="text-xs text-blue-600 hover:text-blue-700 font-medium"
            >
              {showUnifiedEditor ? "Close editor" : "Edit Clip"}
            </button>
            <button
              onClick={() => setShowCaption(!showCaption)}
              className="text-xs text-blue-600 hover:text-blue-700"
            >
              {showCaption ? "Hide caption tools" : "Generate social caption"}
            </button>
          </div>
          {showCaption && <CaptionSuggestion clipId={clip.id} />}
        </div>
      </div>

      {/* Unified Clip Editor (expanded below card) */}
      {showUnifiedEditor && (
        <div className="px-4 pb-4">
          <UnifiedClipEditor
            clip={{ ...clip, job_id: jobId }}
            onSave={handleEditorSave}
            onClose={() => setShowUnifiedEditor(false)}
          />
        </div>
      )}
    </div>
  );
}

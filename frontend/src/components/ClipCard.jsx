import { useState } from "react";
import VideoPreview from "./VideoPreview";

const PLATFORM_UPLOAD_URLS = {
  instagram: "https://www.instagram.com/",
  youtube: "https://www.youtube.com/upload",
  tiktok: "https://www.tiktok.com/upload",
};

const PLATFORM_LABELS = {
  instagram: "Instagram",
  youtube: "YouTube",
  tiktok: "TikTok",
};

const PLATFORM_POST_STYLES = {
  instagram:
    "bg-gradient-to-r from-purple-500 to-pink-500 hover:from-purple-600 hover:to-pink-600 text-white",
  youtube: "bg-red-600 hover:bg-red-700 text-white",
  tiktok: "bg-gray-900 hover:bg-black text-white",
};

export default function ClipCard({ clip, jobId }) {
  const [copiedPlatform, setCopiedPlatform] = useState(null);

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

  return (
    <div className="bg-white border border-gray-200 rounded-lg overflow-hidden">
      <div className="flex flex-col md:flex-row">
        {/* Video Preview */}
        <div className="md:w-64 flex-shrink-0">
          <VideoPreview src={clip.preview_url} />
        </div>

        {/* Clip Info */}
        <div className="flex-1 p-4">
          <div className="flex items-start justify-between">
            <div>
              <h3 className="text-lg font-semibold text-gray-900">{clip.title}</h3>
              <p className="text-sm text-gray-500 mt-1">{clip.description}</p>
            </div>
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
            {clip.exports.map((exp) => (
              <div key={exp.platform} className="flex items-center gap-1">
                <a
                  href={exp.download_url}
                  download
                  className="bg-gray-100 hover:bg-gray-200 text-gray-700 text-sm px-3 py-1.5 rounded transition-colors"
                >
                  {PLATFORM_LABELS[exp.platform] || exp.platform}
                </a>
                <button
                  type="button"
                  onClick={() => handlePost(exp.platform)}
                  className={`text-sm px-3 py-1.5 rounded transition-colors ${PLATFORM_POST_STYLES[exp.platform] || "bg-blue-600 hover:bg-blue-700 text-white"}`}
                >
                  {copiedPlatform === exp.platform ? "Copied!" : "Post"}
                </button>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

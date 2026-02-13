import VideoPreview from "./VideoPreview";

export default function ClipCard({ clip, jobId }) {
  const formatTime = (seconds) => {
    const m = Math.floor(seconds / 60);
    const s = Math.floor(seconds % 60);
    return `${m}:${s.toString().padStart(2, "0")}`;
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

          {/* Download buttons */}
          <div className="flex gap-2 mt-4">
            {clip.exports.map((exp) => (
              <a
                key={exp.platform}
                href={exp.download_url}
                download
                className="bg-gray-100 hover:bg-gray-200 text-gray-700 text-sm px-3 py-1.5 rounded transition-colors"
              >
                {exp.platform === "instagram"
                  ? "Instagram"
                  : exp.platform === "youtube"
                    ? "YouTube"
                    : "TikTok"}
              </a>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

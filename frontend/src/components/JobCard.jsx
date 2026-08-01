import { Link } from "react-router-dom";
import { statusLabel } from "../jobStatus";

const STATUS_COLORS = {
  queued: "bg-gray-600",
  downloading: "bg-blue-600",
  waiting_for_gpu: "bg-blue-500",
  transcribing: "bg-blue-600",
  analyzing: "bg-blue-600",
  extracting: "bg-blue-600",
  cropping: "bg-blue-600",
  captioning: "bg-blue-600",
  exporting: "bg-blue-600",
  complete: "bg-green-600",
  failed: "bg-red-600",
};

function timeAgo(dateStr) {
  const diff = Date.now() - new Date(dateStr).getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  return `${days}d ago`;
}

export default function JobCard({ job }) {
  const isRunning = !["complete", "failed"].includes(job.status);

  return (
    <Link
      to={`/jobs/${job.id}`}
      className="block bg-white border border-gray-200 rounded-lg p-4 hover:border-gray-300 transition-colors"
      title={`View details and clips for this job (${statusLabel(job.status)})`}
    >
      <div className="flex items-start justify-between">
        <div className="flex-1 min-w-0">
          <p className="text-sm text-gray-900 truncate">
            {job.title
              || (job.source_type === "youtube"
                ? job.source_url
                : job.source_filename || "Uploaded video")}
          </p>
          <div className="flex items-center gap-2 mt-1">
            <span
              className={`text-xs px-2 py-0.5 rounded-full text-white ${STATUS_COLORS[job.status] || "bg-gray-600"}`}
            >
              {statusLabel(job.status)}
            </span>
            <span className="text-xs text-gray-400">{timeAgo(job.created_at)}</span>
            {job.created_by && (
              <span className="text-xs text-gray-400">
                by {job.created_by.name}
              </span>
            )}
            {job.status === "complete" && (
              <span className="text-xs text-gray-400">
                {job.clips.length} clip{job.clips.length !== 1 ? "s" : ""}
              </span>
            )}
          </div>
        </div>
        {isRunning && (
          <div className="w-5 h-5 border-2 border-blue-600 border-t-transparent rounded-full animate-spin flex-shrink-0 ml-3" />
        )}
      </div>

      {job.tags.length > 0 && (
        <div className="flex flex-wrap gap-1 mt-2">
          {job.tags.map((t) => (
            <span
              key={t.id}
              className="text-xs px-2 py-0.5 rounded-full"
              style={{ backgroundColor: t.color + "30", color: t.color }}
            >
              {t.name}
            </span>
          ))}
        </div>
      )}
    </Link>
  );
}

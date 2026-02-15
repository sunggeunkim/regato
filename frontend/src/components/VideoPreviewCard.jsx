export default function VideoPreviewCard({ metadata }) {
  if (!metadata) return null;

  const formatDuration = (s) => {
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const sec = Math.floor(s % 60);
    return h > 0 ? `${h}:${m.toString().padStart(2,"0")}:${sec.toString().padStart(2,"0")}` : `${m}:${sec.toString().padStart(2,"0")}`;
  };

  return (
    <div className="border border-gray-200 rounded-lg p-3 flex gap-3 items-start">
      {metadata.thumbnail && (
        <img src={metadata.thumbnail} alt="" className="w-32 h-20 object-cover rounded" />
      )}
      <div>
        <p className="text-sm font-medium text-gray-900">{metadata.title}</p>
        <div className="flex gap-3 mt-1 text-xs text-gray-400">
          {metadata.duration && <span>{formatDuration(metadata.duration)}</span>}
          {metadata.resolution && <span>{metadata.resolution}</span>}
        </div>
      </div>
    </div>
  );
}

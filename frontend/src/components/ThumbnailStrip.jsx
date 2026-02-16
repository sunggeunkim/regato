import { useState, useEffect } from "react";
import { getThumbnailStripUrl } from "../api";

export default function ThumbnailStrip({
  jobId,
  startTime,
  endTime,
  trimStart,
  trimEnd,
  count = 10,
}) {
  const [thumbnails, setThumbnails] = useState(null);
  const [error, setError] = useState(false);
  const duration = endTime - startTime;

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const url = getThumbnailStripUrl(jobId, startTime, endTime, count);
        const res = await fetch(url);
        if (!res.ok) {
          setError(true);
          return;
        }
        const data = await res.json();
        if (!cancelled) setThumbnails(data.thumbnails || []);
      } catch {
        if (!cancelled) setError(true);
      }
    }
    load();
    return () => { cancelled = true; };
  }, [jobId, startTime, endTime, count]);

  if (error) return null;

  return (
    <div className="flex w-full h-12 rounded overflow-hidden bg-gray-100">
      {thumbnails
        ? thumbnails.map((thumb, i) => {
            const thumbTime = (i / count) * duration;
            const inTrim =
              thumbTime >= (trimStart ?? 0) && thumbTime <= (trimEnd ?? duration);
            return (
              <div key={i} className="flex-1 relative">
                <img
                  src={thumb.url}
                  alt={`Frame at ${thumb.time?.toFixed(1) ?? i}s`}
                  className="w-full h-full object-cover"
                />
                {!inTrim && (
                  <div className="absolute inset-0 bg-gray-800/40" />
                )}
              </div>
            );
          })
        : Array.from({ length: count }, (_, i) => (
            <div
              key={i}
              className="flex-1 bg-gray-200 animate-pulse"
            />
          ))}
    </div>
  );
}

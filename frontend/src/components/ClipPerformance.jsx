import { useState, useEffect } from "react";
import { getClipPerformance } from "../api";

export default function ClipPerformance({ clipId }) {
  const [metrics, setMetrics] = useState(null);

  useEffect(() => {
    if (!clipId) return;
    getClipPerformance(clipId).then(data => setMetrics(data.metrics || null)).catch(() => {});
  }, [clipId]);

  if (!metrics) return null;

  return (
    <div className="flex gap-3 text-xs text-gray-400 mt-2">
      <span>{metrics.views} views</span>
      <span>{metrics.likes} likes</span>
      <span>{metrics.comments} comments</span>
      <span>{metrics.shares} shares</span>
    </div>
  );
}

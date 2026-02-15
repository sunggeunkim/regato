import { useState, useEffect } from "react";
import { getTranscript } from "../api";

export default function TranscriptViewer({ jobId, clips = [] }) {
  const [transcript, setTranscript] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    getTranscript(jobId).then(data => {
      setTranscript(data);
      setLoading(false);
    }).catch(() => setLoading(false));
  }, [jobId]);

  if (loading) return <p className="text-sm text-gray-400">Loading transcript...</p>;
  if (!transcript) return <p className="text-sm text-gray-400">No transcript available</p>;

  const formatTime = (s) => {
    const m = Math.floor(s / 60);
    const sec = Math.floor(s % 60);
    return `${m}:${sec.toString().padStart(2, "0")}`;
  };

  const isInClip = (time) => clips.some(c => time >= c.start_time && time <= c.end_time);

  return (
    <div className="border border-gray-200 rounded-lg p-4 max-h-96 overflow-y-auto">
      <h3 className="text-sm font-semibold text-gray-700 mb-3">Transcript</h3>
      <div className="space-y-1">
        {transcript.segments?.map((seg, i) => (
          <div key={i} className={`flex gap-2 text-sm py-0.5 ${isInClip(seg.start) ? "bg-blue-50 rounded px-1" : ""}`}>
            <span className="text-gray-400 font-mono text-xs whitespace-nowrap mt-0.5">{formatTime(seg.start)}</span>
            <span className="text-gray-700">{seg.text}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

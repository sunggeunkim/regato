import { useState, useEffect } from "react";
import { getTranscript, updateTranscript } from "../api";
import { forgetJobWords } from "../clipEditorData";

export default function TranscriptViewer({ jobId, clips = [], editable = false }) {
  const [transcript, setTranscript] = useState(null);
  const [loading, setLoading] = useState(true);
  const [editedSegments, setEditedSegments] = useState({});
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);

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

  const hasDirtyEdits = Object.keys(editedSegments).length > 0;

  const handleTextChange = (index, newText) => {
    const original = transcript.segments[index].text;
    if (newText === original) {
      const next = { ...editedSegments };
      delete next[index];
      setEditedSegments(next);
    } else {
      setEditedSegments({ ...editedSegments, [index]: newText });
    }
    setSaved(false);
  };

  const handleSave = async () => {
    setSaving(true);
    const updatedSegments = transcript.segments.map((seg, i) => ({
      ...seg,
      text: editedSegments[i] !== undefined ? editedSegments[i] : seg.text,
    }));
    await updateTranscript(jobId, updatedSegments);

    // A clip editor on this page holds the words this job said, remembered per
    // job so twenty editor opens do not fetch the same 700 KB twenty times.
    // Those words have just changed, so the memo has to go - otherwise the next
    // editor opens on the text the user has already corrected, and captions it.
    forgetJobWords(jobId);

    // Update local state
    setTranscript({ ...transcript, segments: updatedSegments });
    setEditedSegments({});
    setSaving(false);
    setSaved(true);
    setTimeout(() => setSaved(false), 3000);
  };

  return (
    <div className="border border-gray-200 rounded-lg p-4 max-h-96 overflow-y-auto">
      <div className="flex items-center justify-between mb-3">
        <h3 className="text-sm font-semibold text-gray-700">Transcript</h3>
        {editable && hasDirtyEdits && (
          <button
            onClick={handleSave}
            disabled={saving}
            className="text-sm bg-blue-600 text-white px-3 py-1 rounded hover:bg-blue-700 disabled:opacity-50"
          >
            {saving ? "Saving..." : "Save changes"}
          </button>
        )}
        {editable && saved && (
          <span className="text-sm text-green-600">Saved</span>
        )}
      </div>
      <div className="space-y-1">
        {transcript.segments?.map((seg, i) => (
          <div key={i} className={`flex gap-2 text-sm py-0.5 ${isInClip(seg.start) ? "bg-blue-50 rounded px-1" : ""}`}>
            <span className="text-gray-400 font-mono text-xs whitespace-nowrap mt-0.5">{formatTime(seg.start)}</span>
            {editable ? (
              <input
                type="text"
                value={editedSegments[i] !== undefined ? editedSegments[i] : seg.text}
                onChange={(e) => handleTextChange(i, e.target.value)}
                className={`flex-1 text-sm bg-transparent border-b px-1 py-0 text-gray-700 focus:outline-none focus:border-blue-500 ${
                  editedSegments[i] !== undefined ? "border-blue-300 bg-blue-50/50" : "border-transparent hover:border-gray-300"
                }`}
              />
            ) : (
              <span className="text-gray-700">{seg.text}</span>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

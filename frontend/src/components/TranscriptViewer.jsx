import { useCallback, useEffect, useMemo, useState } from "react";
import { getTranscript, updateTranscript } from "../api";
import { forgetJobWords } from "../clipEditorData";
import { buildTranscriptRows } from "../transcriptRows";
import TranscriptRow from "./TranscriptRow";

// A stable stand-in for a caller that names no clips, so the default does not
// hand useMemo a fresh array on every render and undo the memo.
const NO_CLIPS = [];

export default function TranscriptViewer({ jobId, clips = NO_CLIPS, editable = false }) {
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

  // What each row draws that typing cannot change: its clock reading and
  // whether it falls inside one of the job's clips. Worked out once for the
  // whole list rather than per row per render - see transcriptRows.js.
  const segments = transcript?.segments;
  const rows = useMemo(() => buildTranscriptRows(segments || [], clips), [segments, clips]);

  // One handler for every row, so a memoised row's props do not change when a
  // different row is typed in. It reads the previous edits rather than closing
  // over them for the same reason.
  const handleTextChange = useCallback((index, newText) => {
    setEditedSegments((prev) => {
      const original = segments?.[index]?.text;
      if (newText === original) {
        if (prev[index] === undefined) return prev;
        const next = { ...prev };
        delete next[index];
        return next;
      }
      return { ...prev, [index]: newText };
    });
    setSaved(false);
  }, [segments]);

  if (loading) return <p className="text-sm text-gray-400">Loading transcript...</p>;
  if (!transcript) return <p className="text-sm text-gray-400">No transcript available</p>;

  const hasDirtyEdits = Object.keys(editedSegments).length > 0;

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
        {rows.map((row, i) => (
          <TranscriptRow
            key={i}
            index={i}
            time={row.time}
            text={row.text}
            editedText={editedSegments[i]}
            inClip={row.inClip}
            editable={editable}
            onChange={handleTextChange}
          />
        ))}
      </div>
    </div>
  );
}

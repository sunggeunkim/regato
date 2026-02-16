import { useState, useEffect } from "react";
import { getClipTranscript, editClipTranscript, fixClipTranscriptTypos } from "../api";

export default function CaptionEditor({ clipId, onClose, onSaved }) {
  const [words, setWords] = useState([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [fixing, setFixing] = useState(false);
  const [error, setError] = useState(null);
  const [editMode, setEditMode] = useState("text"); // "text" or "words"

  useEffect(() => {
    loadTranscript();
  }, [clipId]);

  const loadTranscript = async () => {
    setLoading(true);
    setError(null);
    try {
      console.log('Loading transcript for clip:', clipId);
      const data = await getClipTranscript(clipId);
      console.log('Transcript loaded:', data);
      setWords(data.words || []);
    } catch (err) {
      const errorMsg = err.message || "Failed to load transcript";
      setError(errorMsg);
      console.error('Failed to load transcript:', err);
    } finally {
      setLoading(false);
    }
  };

  const handleSave = async () => {
    setSaving(true);
    setError(null);
    try {
      await editClipTranscript(clipId, words);
      if (onSaved) onSaved();
      onClose();
    } catch (err) {
      setError("Failed to save transcript");
      console.error(err);
    } finally {
      setSaving(false);
    }
  };

  const handleFixTypos = async () => {
    setFixing(true);
    setError(null);
    try {
      const result = await fixClipTranscriptTypos(clipId, words);
      setWords(result.words);
    } catch (err) {
      setError("Failed to fix typos");
      console.error(err);
    } finally {
      setFixing(false);
    }
  };

  const handleTextChange = (text) => {
    // Parse text back into words array, preserving timestamps
    const newText = text.trim();
    const textWords = newText.split(/\s+/).filter(w => w.length > 0);

    // Try to map new words to existing timestamps
    const newWords = textWords.map((word, i) => {
      if (i < words.length) {
        // Reuse existing timestamp
        return { text: word, start: words[i].start, end: words[i].end };
      } else {
        // Estimate timestamp if new word added
        const lastWord = words[words.length - 1];
        const avgDuration = words.length > 0
          ? (words[words.length - 1].end - words[0].start) / words.length
          : 0.3;
        const start = lastWord ? lastWord.end : 0;
        return { text: word, start, end: start + avgDuration };
      }
    });

    setWords(newWords);
  };

  const handleWordChange = (index, field, value) => {
    const newWords = [...words];
    if (field === "text") {
      newWords[index].text = value;
    } else {
      newWords[index][field] = parseFloat(value) || 0;
    }
    setWords(newWords);
  };

  const handleDeleteWord = (index) => {
    setWords(words.filter((_, i) => i !== index));
  };

  const getText = () => {
    return words.map(w => w.text).join(" ");
  };

  if (loading) {
    return (
      <div className="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50">
        <div className="bg-white rounded-lg p-6 max-w-4xl w-full mx-4">
          <p className="text-gray-600">Loading transcript...</p>
        </div>
      </div>
    );
  }

  return (
    <div className="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50 overflow-y-auto p-4">
      <div className="bg-white rounded-lg max-w-4xl w-full my-8">
        {/* Header */}
        <div className="flex items-center justify-between p-6 border-b">
          <h2 className="text-xl font-semibold text-gray-900">Edit Captions</h2>
          <button
            onClick={onClose}
            className="text-gray-400 hover:text-gray-600"
          >
            <svg className="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>

        {/* Mode Toggle */}
        <div className="px-6 pt-4 flex gap-2">
          <button
            onClick={() => setEditMode("text")}
            className={`px-3 py-1.5 text-sm rounded transition-colors ${
              editMode === "text"
                ? "bg-blue-600 text-white"
                : "bg-gray-100 text-gray-600 hover:bg-gray-200"
            }`}
          >
            Simple Text
          </button>
          <button
            onClick={() => setEditMode("words")}
            className={`px-3 py-1.5 text-sm rounded transition-colors ${
              editMode === "words"
                ? "bg-blue-600 text-white"
                : "bg-gray-100 text-gray-600 hover:bg-gray-200"
            }`}
          >
            Word-by-Word
          </button>
        </div>

        {/* Content */}
        <div className="p-6 max-h-[60vh] overflow-y-auto">
          {error && (
            <div className="mb-4 p-3 bg-red-50 text-red-600 rounded text-sm">
              {error}
            </div>
          )}

          {editMode === "text" ? (
            <div>
              <p className="text-sm text-gray-500 mb-2">
                Edit the text below. Timing will be automatically adjusted.
              </p>
              <textarea
                value={getText()}
                onChange={(e) => handleTextChange(e.target.value)}
                className="w-full h-64 p-3 border border-gray-300 rounded focus:outline-none focus:border-blue-500 resize-none font-mono text-sm"
                placeholder="Enter caption text..."
              />
            </div>
          ) : (
            <div className="space-y-2">
              <p className="text-sm text-gray-500 mb-3">
                Edit individual words and their timing. Click the × to delete a word.
              </p>
              {words.map((word, i) => (
                <div key={i} className="flex items-center gap-2 p-2 bg-gray-50 rounded hover:bg-gray-100">
                  <input
                    type="text"
                    value={word.text}
                    onChange={(e) => handleWordChange(i, "text", e.target.value)}
                    className="flex-1 px-2 py-1 text-sm border border-gray-300 rounded focus:outline-none focus:border-blue-500"
                  />
                  <input
                    type="number"
                    value={word.start.toFixed(2)}
                    onChange={(e) => handleWordChange(i, "start", e.target.value)}
                    step="0.01"
                    className="w-20 px-2 py-1 text-sm border border-gray-300 rounded focus:outline-none focus:border-blue-500"
                    title="Start time (seconds)"
                  />
                  <span className="text-gray-400">→</span>
                  <input
                    type="number"
                    value={word.end.toFixed(2)}
                    onChange={(e) => handleWordChange(i, "end", e.target.value)}
                    step="0.01"
                    className="w-20 px-2 py-1 text-sm border border-gray-300 rounded focus:outline-none focus:border-blue-500"
                    title="End time (seconds)"
                  />
                  <button
                    onClick={() => handleDeleteWord(i)}
                    className="text-red-500 hover:text-red-700 text-lg font-bold"
                    title="Delete word"
                  >
                    ×
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between p-6 border-t bg-gray-50">
          <p className="text-sm text-gray-500">
            {words.length} word{words.length !== 1 ? "s" : ""}
          </p>
          <div className="flex gap-2">
            <button
              onClick={onClose}
              className="px-4 py-2 text-gray-600 hover:text-gray-800 transition-colors"
            >
              Cancel
            </button>
            <button
              onClick={handleFixTypos}
              disabled={fixing || words.length === 0}
              className="px-4 py-2 bg-purple-600 text-white rounded hover:bg-purple-700 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
              title="Use AI to fix typos and transcription errors"
            >
              {fixing ? "Fixing..." : "Fix Typos"}
            </button>
            <button
              onClick={handleSave}
              disabled={saving || words.length === 0}
              className="px-4 py-2 bg-blue-600 text-white rounded hover:bg-blue-700 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {saving ? "Saving..." : "Save & Re-caption"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

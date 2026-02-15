import { useState, useEffect } from "react";
import { listVoices, generateTTS } from "../api";

export default function NarrationPanel({ clipId }) {
  const [voices, setVoices] = useState([]);
  const [voiceId, setVoiceId] = useState("alloy");
  const [text, setText] = useState("");
  const [loading, setLoading] = useState(false);
  const [audioUrl, setAudioUrl] = useState(null);

  useEffect(() => {
    listVoices().then(data => setVoices(data.voices || []));
  }, []);

  const handleGenerate = async () => {
    if (!text.trim()) return;
    setLoading(true);
    try {
      const data = await generateTTS(text, voiceId);
      setAudioUrl(data.audio_url);
    } catch (err) {
      console.error(err);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="border border-gray-200 rounded-lg p-3 mt-2">
      <h4 className="text-xs font-semibold text-gray-600 mb-2">Add Narration</h4>
      <textarea value={text} onChange={e => setText(e.target.value)} placeholder="Enter narration text..." rows={2} className="w-full text-xs bg-white border border-gray-300 rounded px-2 py-1 text-gray-900 placeholder-gray-400 focus:outline-none focus:border-blue-500 resize-y" />
      <div className="flex items-center gap-2 mt-1">
        <select value={voiceId} onChange={e => setVoiceId(e.target.value)} className="text-xs bg-white border border-gray-300 rounded px-2 py-0.5 text-gray-700">
          {voices.map(v => <option key={v.id} value={v.id}>{v.name}</option>)}
        </select>
        <button onClick={handleGenerate} disabled={loading || !text.trim()} className="text-xs bg-blue-600 text-white px-2 py-0.5 rounded hover:bg-blue-700 disabled:opacity-50">
          {loading ? "Generating..." : "Generate"}
        </button>
      </div>
      {audioUrl && <audio src={audioUrl} controls className="mt-2 w-full h-8" />}
    </div>
  );
}

import { useState } from "react";
import { translateJob } from "../api";

const LANGUAGES = [
  "Spanish", "French", "German", "Portuguese", "Japanese", "Korean",
  "Chinese", "Arabic", "Hindi", "Russian", "Italian", "Dutch",
];

export default function TranslationPanel({ jobId, onTranslated }) {
  const [lang, setLang] = useState("Spanish");
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState(null);

  const handleTranslate = async () => {
    setLoading(true);
    try {
      const data = await translateJob(jobId, lang);
      setResult(data);
      onTranslated?.(data);
    } catch (err) {
      console.error(err);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="border border-gray-200 rounded-lg p-4">
      <h3 className="text-sm font-semibold text-gray-700 mb-2">Translate Transcript</h3>
      <div className="flex items-center gap-2">
        <select value={lang} onChange={e => setLang(e.target.value)} className="text-sm bg-white border border-gray-300 rounded px-2 py-1 text-gray-700 focus:outline-none focus:border-blue-500">
          {LANGUAGES.map(l => <option key={l} value={l}>{l}</option>)}
        </select>
        <button onClick={handleTranslate} disabled={loading} className="text-sm bg-blue-600 text-white px-3 py-1 rounded hover:bg-blue-700 disabled:opacity-50">
          {loading ? "Translating..." : "Translate"}
        </button>
      </div>
      {result && <p className="text-xs text-green-600 mt-2">Translation complete</p>}
    </div>
  );
}

import { useState } from "react";
import { suggestCaption } from "../api";

export default function CaptionSuggestion({ clipId, platform = "instagram" }) {
  const [caption, setCaption] = useState("");
  const [loading, setLoading] = useState(false);
  const [copied, setCopied] = useState(false);

  const handleGenerate = async () => {
    setLoading(true);
    try {
      const data = await suggestCaption(clipId, platform);
      setCaption(data.caption || "");
    } catch (err) {
      console.error(err);
    } finally {
      setLoading(false);
    }
  };

  const handleCopy = async () => {
    await navigator.clipboard.writeText(caption);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <div className="mt-2">
      {!caption ? (
        <button onClick={handleGenerate} disabled={loading} className="text-xs text-blue-600 hover:text-blue-700 disabled:opacity-50">
          {loading ? "Generating..." : "Generate Caption"}
        </button>
      ) : (
        <div className="space-y-1">
          <pre className="text-xs text-gray-600 whitespace-pre-wrap bg-gray-50 rounded p-2 max-h-32 overflow-y-auto">{caption}</pre>
          <button onClick={handleCopy} className="text-xs text-blue-600 hover:text-blue-700">
            {copied ? "Copied!" : "Copy caption"}
          </button>
        </div>
      )}
    </div>
  );
}

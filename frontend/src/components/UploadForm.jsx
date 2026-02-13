import { useState, useRef } from "react";
import { createJobFromURL, createJobFromFile } from "../api";

const ALL_PLATFORMS = [
  { key: "instagram", label: "Instagram" },
  { key: "youtube", label: "YouTube" },
  { key: "tiktok", label: "TikTok" },
];

export default function UploadForm({ onJobCreated, disabled, projectId = null }) {
  const [url, setUrl] = useState("");
  const [title, setTitle] = useState("");
  const [platforms, setPlatforms] = useState(["instagram", "youtube", "tiktok"]);
  const [loading, setLoading] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const fileInputRef = useRef(null);

  const togglePlatform = (key) => {
    setPlatforms((prev) =>
      prev.includes(key) ? prev.filter((p) => p !== key) : [...prev, key]
    );
  };

  const platformsStr = platforms.join(",");

  const handleSubmitURL = async (e) => {
    e.preventDefault();
    if (!url.trim() || !platforms.length || loading || disabled) return;

    setLoading(true);
    try {
      const result = await createJobFromURL(url.trim(), projectId, title.trim() || null, platformsStr);
      onJobCreated(result.job_id);
      setUrl("");
      setTitle("");
    } catch (err) {
      console.error("Failed to create job:", err);
    } finally {
      setLoading(false);
    }
  };

  const handleFileUpload = async (file) => {
    if (!file || !platforms.length || loading || disabled) return;

    setLoading(true);
    try {
      const result = await createJobFromFile(file, projectId, title.trim() || null, platformsStr);
      onJobCreated(result.job_id);
      setTitle("");
    } catch (err) {
      console.error("Failed to upload file:", err);
    } finally {
      setLoading(false);
    }
  };

  const handleDrop = (e) => {
    e.preventDefault();
    setDragOver(false);
    const file = e.dataTransfer.files[0];
    if (file && file.type.startsWith("video/")) {
      handleFileUpload(file);
    }
  };

  return (
    <div className="space-y-4">
      {/* URL Input */}
      <form onSubmit={handleSubmitURL} className="space-y-3">
        <div className="flex gap-3">
          <input
            type="text"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="Paste a YouTube URL..."
            disabled={loading || disabled}
            className="flex-1 bg-white border border-gray-300 rounded-lg px-4 py-3 text-gray-900 placeholder-gray-400 focus:outline-none focus:border-blue-500 disabled:opacity-50"
          />
          <button
            type="submit"
            disabled={!url.trim() || !platforms.length || loading || disabled}
            className="bg-blue-600 hover:bg-blue-700 disabled:bg-gray-200 disabled:text-gray-400 text-white font-medium px-6 py-3 rounded-lg transition-colors"
          >
            {loading ? "Processing..." : "Create Shorts"}
          </button>
        </div>
        <input
          type="text"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="Title (optional, auto-detected for YouTube)"
          disabled={loading || disabled}
          className="w-full bg-white border border-gray-300 rounded-lg px-4 py-2 text-sm text-gray-900 placeholder-gray-400 focus:outline-none focus:border-blue-500 disabled:opacity-50"
        />
        {/* Platform checkboxes */}
        <div className="flex items-center gap-4">
          <span className="text-sm text-gray-500">Export for:</span>
          {ALL_PLATFORMS.map(({ key, label }) => (
            <label
              key={key}
              className={`flex items-center gap-1.5 text-sm cursor-pointer ${
                disabled || loading ? "opacity-50 pointer-events-none" : ""
              }`}
            >
              <input
                type="checkbox"
                checked={platforms.includes(key)}
                onChange={() => togglePlatform(key)}
                disabled={loading || disabled}
                className="rounded border-gray-300 text-blue-600 focus:ring-blue-500"
              />
              {label}
            </label>
          ))}
        </div>
      </form>

      {/* File Upload Drop Zone */}
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={handleDrop}
        onClick={() => fileInputRef.current?.click()}
        className={`border-2 border-dashed rounded-lg p-8 text-center cursor-pointer transition-colors ${
          dragOver
            ? "border-blue-500 bg-blue-500/10"
            : "border-gray-300 hover:border-gray-400"
        } ${disabled ? "opacity-50 pointer-events-none" : ""}`}
      >
        <p className="text-gray-500">
          {dragOver ? "Drop video here" : "Or drag & drop a video file"}
        </p>
        <input
          ref={fileInputRef}
          type="file"
          accept="video/*"
          className="hidden"
          onChange={(e) => handleFileUpload(e.target.files[0])}
        />
      </div>
    </div>
  );
}

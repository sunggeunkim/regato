import { useState, useRef } from "react";
import { createJobFromURL, createJobFromFile } from "../api";

export default function UploadForm({ onJobCreated, disabled, projectId = null }) {
  const [url, setUrl] = useState("");
  const [loading, setLoading] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const fileInputRef = useRef(null);

  const handleSubmitURL = async (e) => {
    e.preventDefault();
    if (!url.trim() || loading || disabled) return;

    setLoading(true);
    try {
      const result = await createJobFromURL(url.trim(), projectId);
      onJobCreated(result.job_id);
      setUrl("");
    } catch (err) {
      console.error("Failed to create job:", err);
    } finally {
      setLoading(false);
    }
  };

  const handleFileUpload = async (file) => {
    if (!file || loading || disabled) return;

    setLoading(true);
    try {
      const result = await createJobFromFile(file, projectId);
      onJobCreated(result.job_id);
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
      <form onSubmit={handleSubmitURL} className="flex gap-3">
        <input
          type="text"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          placeholder="Paste a YouTube URL..."
          disabled={loading || disabled}
          className="flex-1 bg-gray-800 border border-gray-700 rounded-lg px-4 py-3 text-white placeholder-gray-500 focus:outline-none focus:border-blue-500 disabled:opacity-50"
        />
        <button
          type="submit"
          disabled={!url.trim() || loading || disabled}
          className="bg-blue-600 hover:bg-blue-700 disabled:bg-gray-700 disabled:text-gray-500 text-white font-medium px-6 py-3 rounded-lg transition-colors"
        >
          {loading ? "Processing..." : "Create Shorts"}
        </button>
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
            : "border-gray-700 hover:border-gray-600"
        } ${disabled ? "opacity-50 pointer-events-none" : ""}`}
      >
        <p className="text-gray-400">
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

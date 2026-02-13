import { useState, useRef, useEffect } from "react";
import {
  createJobFromURL,
  createJobFromFile,
  getLatestPrompt,
  listPromptVersions,
} from "../api";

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

  // Mode
  const [mode, setMode] = useState("ai");

  // AI mode state
  const [systemPrompt, setSystemPrompt] = useState("");
  const [minDuration, setMinDuration] = useState(15);
  const [maxDuration, setMaxDuration] = useState(60);
  const [promptVersions, setPromptVersions] = useState([]);
  const [showPromptEditor, setShowPromptEditor] = useState(false);

  // Manual mode state
  const [segments, setSegments] = useState([{ start: "", end: "", title: "" }]);

  // Load latest prompt and version history when projectId changes
  useEffect(() => {
    if (!projectId) return;
    getLatestPrompt(projectId).then((data) => {
      setSystemPrompt(data.system_prompt);
      setMinDuration(data.min_clip_duration);
      setMaxDuration(data.max_clip_duration);
    });
    listPromptVersions(projectId).then((data) => {
      setPromptVersions(data.prompts || []);
    });
  }, [projectId]);

  const togglePlatform = (key) => {
    setPlatforms((prev) =>
      prev.includes(key) ? prev.filter((p) => p !== key) : [...prev, key]
    );
  };

  const platformsStr = platforms.join(",");

  // Segment helpers
  const addSegment = () =>
    setSegments([...segments, { start: "", end: "", title: "" }]);
  const removeSegment = (i) =>
    setSegments(segments.filter((_, idx) => idx !== i));
  const updateSegment = (i, field, value) => {
    const updated = [...segments];
    updated[i] = { ...updated[i], [field]: value };
    setSegments(updated);
  };

  const buildOptions = () => {
    const options = { mode };
    if (mode === "manual") {
      options.manual_segments = segments
        .filter((s) => s.start !== "" && s.end !== "")
        .map((s) => ({
          start: parseFloat(s.start),
          end: parseFloat(s.end),
          title: s.title || undefined,
        }));
    } else {
      options.system_prompt = systemPrompt;
      options.min_clip_duration = minDuration;
      options.max_clip_duration = maxDuration;
    }
    return options;
  };

  const hasValidSegments =
    mode === "manual" &&
    segments.some(
      (s) =>
        s.start !== "" &&
        s.end !== "" &&
        parseFloat(s.end) > parseFloat(s.start)
    );

  const canSubmit =
    platforms.length > 0 &&
    !loading &&
    !disabled &&
    (mode === "ai" || hasValidSegments);

  const handleSubmitURL = async (e) => {
    e.preventDefault();
    if (!url.trim() || !canSubmit) return;

    setLoading(true);
    try {
      const result = await createJobFromURL(
        url.trim(),
        projectId,
        title.trim() || null,
        platformsStr,
        buildOptions()
      );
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
    if (!file || !canSubmit) return;

    setLoading(true);
    try {
      const result = await createJobFromFile(
        file,
        projectId,
        title.trim() || null,
        platformsStr,
        buildOptions()
      );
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

  const handleLoadVersion = (e) => {
    const ver = parseInt(e.target.value);
    const pv = promptVersions.find((p) => p.version === ver);
    if (pv) {
      setSystemPrompt(pv.system_prompt);
      setMinDuration(pv.min_clip_duration);
      setMaxDuration(pv.max_clip_duration);
    }
  };

  return (
    <div className="space-y-4">
      {/* Mode Toggle */}
      <div className="flex items-center gap-3">
        <span className="text-sm text-gray-500">Mode:</span>
        <button
          type="button"
          onClick={() => setMode("ai")}
          className={`text-sm px-3 py-1 rounded-full transition-colors ${
            mode === "ai"
              ? "bg-blue-600 text-white"
              : "bg-gray-200 text-gray-600 hover:bg-gray-300"
          }`}
        >
          AI Selection
        </button>
        <button
          type="button"
          onClick={() => setMode("manual")}
          className={`text-sm px-3 py-1 rounded-full transition-colors ${
            mode === "manual"
              ? "bg-blue-600 text-white"
              : "bg-gray-200 text-gray-600 hover:bg-gray-300"
          }`}
        >
          Manual Clips
        </button>
      </div>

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
            disabled={!url.trim() || !canSubmit}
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

        {/* Manual Mode: Segment Inputs */}
        {mode === "manual" && (
          <div className="border border-gray-200 rounded-lg p-3 space-y-2">
            <p className="text-sm text-gray-500">
              Define clip time ranges (in seconds):
            </p>
            {segments.map((seg, i) => (
              <div key={i} className="flex items-center gap-2">
                <input
                  type="number"
                  placeholder="Start (s)"
                  value={seg.start}
                  onChange={(e) => updateSegment(i, "start", e.target.value)}
                  step="0.1"
                  min="0"
                  disabled={loading || disabled}
                  className="w-28 bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 placeholder-gray-400 focus:outline-none focus:border-blue-500 disabled:opacity-50"
                />
                <span className="text-gray-400 text-sm">to</span>
                <input
                  type="number"
                  placeholder="End (s)"
                  value={seg.end}
                  onChange={(e) => updateSegment(i, "end", e.target.value)}
                  step="0.1"
                  min="0"
                  disabled={loading || disabled}
                  className="w-28 bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 placeholder-gray-400 focus:outline-none focus:border-blue-500 disabled:opacity-50"
                />
                <input
                  type="text"
                  placeholder="Title (optional)"
                  value={seg.title}
                  onChange={(e) => updateSegment(i, "title", e.target.value)}
                  disabled={loading || disabled}
                  className="flex-1 bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 placeholder-gray-400 focus:outline-none focus:border-blue-500 disabled:opacity-50"
                />
                {segments.length > 1 && (
                  <button
                    type="button"
                    onClick={() => removeSegment(i)}
                    className="text-red-400 hover:text-red-600 text-sm"
                  >
                    Remove
                  </button>
                )}
              </div>
            ))}
            <button
              type="button"
              onClick={addSegment}
              className="text-sm text-blue-600 hover:text-blue-700"
            >
              + Add segment
            </button>
          </div>
        )}

        {/* AI Mode: Duration + Prompt Editor */}
        {mode === "ai" && (
          <div className="space-y-2">
            {/* Duration controls */}
            <div className="flex items-center gap-3">
              <span className="text-sm text-gray-500">Clip duration:</span>
              <input
                type="number"
                value={minDuration}
                onChange={(e) => setMinDuration(parseInt(e.target.value) || 0)}
                min="5"
                max="300"
                disabled={loading || disabled}
                className="w-20 bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 focus:outline-none focus:border-blue-500 disabled:opacity-50"
              />
              <span className="text-gray-400 text-sm">to</span>
              <input
                type="number"
                value={maxDuration}
                onChange={(e) => setMaxDuration(parseInt(e.target.value) || 0)}
                min="10"
                max="600"
                disabled={loading || disabled}
                className="w-20 bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 focus:outline-none focus:border-blue-500 disabled:opacity-50"
              />
              <span className="text-sm text-gray-400">seconds</span>
            </div>

            {/* Prompt editor toggle */}
            <button
              type="button"
              onClick={() => setShowPromptEditor(!showPromptEditor)}
              className="text-sm text-blue-600 hover:text-blue-700"
            >
              {showPromptEditor ? "Hide" : "Edit"} AI prompt
              {promptVersions.length > 0 && (
                <span className="text-gray-400 ml-1">
                  (v{promptVersions[0]?.version || 0})
                </span>
              )}
            </button>

            {showPromptEditor && (
              <div className="space-y-2 border border-gray-200 rounded-lg p-3">
                {/* Version selector */}
                {promptVersions.length > 0 && (
                  <div className="flex items-center gap-2">
                    <span className="text-sm text-gray-500">
                      Load version:
                    </span>
                    <select
                      onChange={handleLoadVersion}
                      defaultValue=""
                      className="text-sm bg-white border border-gray-300 rounded px-2 py-1 text-gray-700 focus:outline-none focus:border-blue-500"
                    >
                      <option value="" disabled>
                        Select version...
                      </option>
                      {promptVersions.map((pv) => (
                        <option key={pv.version} value={pv.version}>
                          v{pv.version} (
                          {new Date(pv.created_at).toLocaleDateString()})
                        </option>
                      ))}
                    </select>
                  </div>
                )}

                <textarea
                  value={systemPrompt}
                  onChange={(e) => setSystemPrompt(e.target.value)}
                  rows={10}
                  disabled={loading || disabled}
                  className="w-full text-sm font-mono bg-white border border-gray-300 rounded-lg px-3 py-2 text-gray-900 placeholder-gray-400 focus:outline-none focus:border-blue-500 disabled:opacity-50 resize-y"
                  placeholder="System prompt for AI analysis..."
                />
                <p className="text-xs text-gray-400">
                  Use {"{min_duration}"} and {"{max_duration}"} as placeholders
                  for clip duration values.
                </p>
              </div>
            )}
          </div>
        )}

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

import { useState } from "react";
import { retryJobWithPrompt } from "../api";

export default function PromptEditor({ jobId, initialPrompt, onRetryStarted }) {
  const [expanded, setExpanded] = useState(false);
  const [systemPrompt, setSystemPrompt] = useState(initialPrompt.system_prompt || "");
  const [userPrompt, setUserPrompt] = useState(initialPrompt.user_prompt || "");
  const [minDuration, setMinDuration] = useState(initialPrompt.min_clip_duration || 30);
  const [maxDuration, setMaxDuration] = useState(initialPrompt.max_clip_duration || 60);
  const [forceTranscribe, setForceTranscribe] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);

  const handleReset = () => {
    setSystemPrompt(initialPrompt.system_prompt || "");
    setUserPrompt(initialPrompt.user_prompt || "");
    setMinDuration(initialPrompt.min_clip_duration || 30);
    setMaxDuration(initialPrompt.max_clip_duration || 60);
    setForceTranscribe(false);
    setError(null);
  };

  const isValid =
    systemPrompt.trim().length > 0 &&
    minDuration < maxDuration &&
    minDuration >= 5 &&
    minDuration <= 300 &&
    maxDuration >= 10 &&
    maxDuration <= 600 &&
    userPrompt.length <= 2000;

  const handleSubmit = async () => {
    if (!isValid) return;

    setSubmitting(true);
    setError(null);
    try {
      const result = await retryJobWithPrompt(jobId, {
        system_prompt: systemPrompt,
        user_prompt: userPrompt || null,
        min_clip_duration: minDuration,
        max_clip_duration: maxDuration,
        force_transcribe: forceTranscribe,
      });
      onRetryStarted(result.job_id);
    } catch (err) {
      setError(err.message);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="border border-gray-200 rounded-lg mb-6">
      {/* Collapsible Header */}
      <button
        onClick={() => setExpanded(!expanded)}
        className="w-full px-4 py-3 flex justify-between items-center hover:bg-gray-50 transition-colors"
      >
        <div className="text-left">
          <span className="font-medium text-gray-900">Edit Prompt & Retry</span>
          <span className="text-xs text-gray-500 ml-2">
            Create new job with modified settings
          </span>
        </div>
        <svg
          className={`w-5 h-5 text-gray-400 transition-transform ${expanded ? "rotate-180" : ""}`}
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
        >
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
        </svg>
      </button>

      {/* Expanded Form */}
      {expanded && (
        <div className="border-t border-gray-200 p-4 space-y-4">
          {/* System Prompt */}
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">
              System Prompt
            </label>
            <textarea
              value={systemPrompt}
              onChange={(e) => setSystemPrompt(e.target.value)}
              rows={8}
              className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500 font-mono text-sm"
              placeholder="Enter system prompt..."
            />
          </div>

          {/* User Prompt */}
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">
              Custom Instructions{" "}
              <span className="text-xs text-gray-500">
                ({userPrompt.length}/2000)
              </span>
            </label>
            <textarea
              value={userPrompt}
              onChange={(e) => setUserPrompt(e.target.value.slice(0, 2000))}
              rows={4}
              className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500 text-sm"
              placeholder="Optional: Add specific instructions for this job..."
            />
          </div>

          {/* Duration Inputs */}
          <div className="grid grid-cols-2 gap-4">
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">
                Min Duration (seconds)
              </label>
              <input
                type="number"
                value={minDuration}
                onChange={(e) => setMinDuration(parseInt(e.target.value) || 5)}
                min={5}
                max={300}
                className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
              />
              <p className="text-xs text-gray-500 mt-1">5-300 seconds</p>
            </div>
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">
                Max Duration (seconds)
              </label>
              <input
                type="number"
                value={maxDuration}
                onChange={(e) => setMaxDuration(parseInt(e.target.value) || 60)}
                min={10}
                max={600}
                className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
              />
              <p className="text-xs text-gray-500 mt-1">10-600 seconds</p>
            </div>
          </div>

          {/* Transcription */}
          <label className="flex items-start gap-2 text-sm text-gray-700 cursor-pointer">
            <input
              type="checkbox"
              checked={forceTranscribe}
              onChange={(e) => setForceTranscribe(e.target.checked)}
              disabled={submitting}
              className="mt-0.5 rounded border-gray-300 text-blue-600 focus:ring-blue-500"
            />
            <span>
              Transcribe from scratch
              <span className="block text-xs text-gray-500">
                For a transcript that came out wrong. The new one replaces what is
                stored for this video, so later jobs get it too.
              </span>
            </span>
          </label>

          {/* Validation Error */}
          {!isValid && !submitting && (
            <div className="text-sm text-red-600">
              {systemPrompt.trim().length === 0 && "System prompt cannot be empty. "}
              {minDuration >= maxDuration && "Min duration must be less than max duration. "}
              {(minDuration < 5 || minDuration > 300) && "Min duration must be 5-300 seconds. "}
              {(maxDuration < 10 || maxDuration > 600) && "Max duration must be 10-600 seconds. "}
              {userPrompt.length > 2000 && "User prompt must be 2000 characters or fewer."}
            </div>
          )}

          {/* Error Display */}
          {error && (
            <div className="p-3 bg-red-50 border border-red-200 rounded-lg text-red-800 text-sm">
              {error}
            </div>
          )}

          {/* Action Buttons */}
          <div className="flex items-center gap-3 pt-2">
            <button
              onClick={handleSubmit}
              disabled={!isValid || submitting}
              className="px-4 py-2 bg-blue-600 hover:bg-blue-500 disabled:opacity-50 disabled:cursor-not-allowed text-white text-sm font-medium rounded-lg transition-colors"
            >
              {submitting ? "Creating new job..." : "Retry with New Prompt"}
            </button>
            <button
              onClick={handleReset}
              disabled={submitting}
              className="px-4 py-2 bg-gray-100 hover:bg-gray-200 disabled:opacity-50 text-gray-700 text-sm font-medium rounded-lg transition-colors"
            >
              Reset
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

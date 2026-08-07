import { useState, useEffect, useMemo, useRef } from "react";

import { STEPS, resolveStepIndex } from "../jobProgressSteps";

// Base estimates (in ms) when video duration is unknown
const BASE_ESTIMATES = {
  download: 30000,      // 30 seconds
  transcribe: 120000,   // 2 minutes fallback
  analyze: 20000,       // 20 seconds (OpenAI API)
  extract: 15000,       // 15 seconds
  crop: 20000,          // 20 seconds
  caption: 15000,       // 15 seconds
  export: 10000,        // 10 seconds
};

// Calculate estimates based on video duration (in seconds)
function getStepEstimates(videoDurationSec) {
  if (!videoDurationSec) return BASE_ESTIMATES;

  const durationMs = videoDurationSec * 1000;

  return {
    download: Math.max(10000, durationMs * 0.05),  // ~5% of duration, min 10s
    transcribe: durationMs * 0.3,                   // ~30% of duration (Whisper on CPU)
    analyze: 20000,                                 // Fixed - API call
    extract: durationMs * 0.1,                      // ~10% of duration
    crop: durationMs * 0.15,                        // ~15% of duration (face detection)
    caption: durationMs * 0.1,                      // ~10% of duration
    export: durationMs * 0.05,                      // ~5% of duration
  };
}

function formatDuration(ms) {
  const totalSec = Math.floor(ms / 1000);
  if (totalSec < 60) return `${totalSec}s`;
  const m = Math.floor(totalSec / 60);
  const s = totalSec % 60;
  return `${m}:${s.toString().padStart(2, "0")}`;
}

function LiveTimer({ startTime }) {
  const [elapsed, setElapsed] = useState(Date.now() - startTime);

  useEffect(() => {
    const id = setInterval(() => setElapsed(Date.now() - startTime), 1000);
    return () => clearInterval(id);
  }, [startTime]);

  return <span>{formatDuration(elapsed)}</span>;
}

export default function JobProgress({ progress, stepTimes = {}, jobStartTime = null, elapsedMs = null, videoDuration = null }) {
  const currentStep = progress?.step || "download";
  const percent = progress?.percent || 0;
  const message = progress?.message || "Starting...";

  // The pipeline reports sub-steps the bar has no bead for ("mixing",
  // "overlays", "preview"...). Holding the last bead reached keeps the bar from
  // greying out and snapping back while one of those runs. The ref is written
  // after commit rather than during render, so a render React abandons cannot
  // leave a bead behind that no committed render ever showed.
  const lastStepIdx = useRef(-1);
  const currentIdx = resolveStepIndex(currentStep, lastStepIdx.current);
  useEffect(() => {
    lastStepIdx.current = currentIdx;
  }, [currentIdx]);

  const [estimatedPercent, setEstimatedPercent] = useState(0);

  // Calculate step estimates based on video duration
  const stepEstimates = useMemo(() => {
    return getStepEstimates(videoDuration);
  }, [videoDuration]);

  // Update estimated progress every 100ms
  useEffect(() => {
    if (!progress?.step) return;

    const stepStart = stepTimes[progress.step]?.start;
    if (!stepStart) return;

    const estimatedDuration = stepEstimates[progress.step] || 30000;

    const interval = setInterval(() => {
      const elapsed = Date.now() - stepStart;
      const estimated = Math.min((elapsed / estimatedDuration) * 100, 95);
      setEstimatedPercent(estimated);
    }, 100); // Update every 100ms for smooth animation

    return () => clearInterval(interval);
  }, [progress?.step, stepTimes, stepEstimates]);

  // Reset when step changes
  useEffect(() => {
    setEstimatedPercent(0);
  }, [progress?.step]);

  // Jump to 100% when backend confirms completion
  useEffect(() => {
    if (progress?.percent >= 100) {
      setEstimatedPercent(100);
    }
  }, [progress?.percent]);

  // Use the higher of backend percent or estimated percent
  const displayPercent = Math.max(progress?.percent || 0, estimatedPercent);

  return (
    <div className="mt-8 bg-white border border-gray-200 rounded-lg p-6">
      {/* Total elapsed time */}
      {(elapsedMs !== null || jobStartTime) && (
        <div className="text-right text-xs text-gray-400 mb-2">
          Elapsed: {elapsedMs !== null ? formatDuration(elapsedMs) : <LiveTimer startTime={jobStartTime} />}
        </div>
      )}

      {/* Step indicators */}
      <div className="flex justify-between mb-6">
        {STEPS.map((step, idx) => {
          const times = stepTimes[step.key];
          const isCompleted = idx < currentIdx;
          const isCurrent = idx === currentIdx;
          const duration = times?.end && times?.start
            ? formatDuration(times.end - times.start)
            : null;

          return (
            <div key={step.key} className="flex flex-col items-center flex-1">
              <div
                className={`w-8 h-8 rounded-full flex items-center justify-center text-sm font-medium ${
                  isCompleted
                    ? "bg-green-600 text-white"
                    : isCurrent
                      ? "bg-blue-600 text-white"
                      : "bg-gray-200 text-gray-400"
                }`}
              >
                {isCompleted ? "\u2713" : idx + 1}
              </div>
              <span
                className={`text-xs mt-1 ${
                  idx <= currentIdx ? "text-gray-700" : "text-gray-400"
                }`}
              >
                {step.label}
              </span>
              {/* Duration for completed steps */}
              {isCompleted && duration && (
                <span className="text-[10px] text-green-600 font-medium">{duration}</span>
              )}
              {/* Live timer for current step */}
              {isCurrent && times?.start && (
                <span className="text-[10px] text-blue-500 font-medium">
                  <LiveTimer startTime={times.start} />
                </span>
              )}
            </div>
          );
        })}
      </div>

      {/* Progress bar */}
      <div className="w-full bg-gray-200 rounded-full h-2 mb-3">
        <div
          className="bg-blue-600 h-2 rounded-full transition-all duration-300"
          style={{ width: `${displayPercent}%` }}
        />
      </div>

      {/* Status message */}
      <p className="text-sm text-gray-500">{message}</p>
    </div>
  );
}

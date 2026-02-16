import { useState, useEffect } from "react";

const STEPS = [
  { key: "download", label: "Download" },
  { key: "transcribe", label: "Transcribe" },
  { key: "analyze", label: "Analyze" },
  { key: "extract", label: "Extract" },
  { key: "crop", label: "Crop" },
  { key: "caption", label: "Caption" },
  { key: "export", label: "Export" },
];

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

export default function JobProgress({ progress, stepTimes = {}, jobStartTime = null, elapsedMs = null }) {
  const currentStep = progress?.step || "download";
  const percent = progress?.percent || 0;
  const message = progress?.message || "Starting...";

  const currentIdx = STEPS.findIndex((s) => s.key === currentStep);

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
          className="bg-blue-600 h-2 rounded-full transition-all duration-500"
          style={{ width: `${percent}%` }}
        />
      </div>

      {/* Status message */}
      <p className="text-sm text-gray-500">{message}</p>
    </div>
  );
}

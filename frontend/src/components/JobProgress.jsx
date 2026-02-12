const STEPS = [
  { key: "download", label: "Download" },
  { key: "transcribe", label: "Transcribe" },
  { key: "analyze", label: "Analyze" },
  { key: "extract", label: "Extract" },
  { key: "crop", label: "Crop" },
  { key: "caption", label: "Caption" },
  { key: "export", label: "Export" },
];

export default function JobProgress({ progress }) {
  const currentStep = progress?.step || "download";
  const percent = progress?.percent || 0;
  const message = progress?.message || "Starting...";

  const currentIdx = STEPS.findIndex((s) => s.key === currentStep);

  return (
    <div className="mt-8 bg-gray-900 border border-gray-800 rounded-lg p-6">
      {/* Step indicators */}
      <div className="flex justify-between mb-6">
        {STEPS.map((step, idx) => (
          <div key={step.key} className="flex flex-col items-center flex-1">
            <div
              className={`w-8 h-8 rounded-full flex items-center justify-center text-sm font-medium ${
                idx < currentIdx
                  ? "bg-green-600 text-white"
                  : idx === currentIdx
                    ? "bg-blue-600 text-white"
                    : "bg-gray-800 text-gray-500"
              }`}
            >
              {idx < currentIdx ? "\u2713" : idx + 1}
            </div>
            <span
              className={`text-xs mt-1 ${
                idx <= currentIdx ? "text-gray-300" : "text-gray-600"
              }`}
            >
              {step.label}
            </span>
          </div>
        ))}
      </div>

      {/* Progress bar */}
      <div className="w-full bg-gray-800 rounded-full h-2 mb-3">
        <div
          className="bg-blue-600 h-2 rounded-full transition-all duration-500"
          style={{ width: `${percent}%` }}
        />
      </div>

      {/* Status message */}
      <p className="text-sm text-gray-400">{message}</p>
    </div>
  );
}

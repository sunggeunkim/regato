const FONT_OPTIONS = [
  { value: "auto", label: "Auto (CJK-aware)" },
  { value: "Arial", label: "Arial" },
  { value: "Impact", label: "Impact" },
  { value: "Helvetica", label: "Helvetica" },
  { value: "Georgia", label: "Georgia" },
  { value: "Courier New", label: "Courier New" },
];

const SIZE_OPTIONS = ["small", "medium", "large"];
const POSITION_OPTIONS = ["top", "center", "bottom"];
const OUTLINE_OPTIONS = ["none", "outline", "shadow", "both"];
const ANIMATION_OPTIONS = ["karaoke", "pop", "none"];

const COLOR_PRESETS = [
  "#FFFFFF", "#FFFF00", "#00FF00", "#FF6B6B", "#00D4FF", "#FF69B4",
];

function ToggleGroup({ options, value, onChange, disabled }) {
  return (
    <div className="flex gap-1">
      {options.map((opt) => (
        <button
          key={opt}
          type="button"
          onClick={() => onChange(opt)}
          disabled={disabled}
          className={`text-xs px-2.5 py-1 rounded-full transition-colors capitalize ${
            value === opt
              ? "bg-blue-600 text-white"
              : "bg-gray-200 text-gray-600 hover:bg-gray-300"
          } disabled:opacity-50`}
        >
          {opt}
        </button>
      ))}
    </div>
  );
}

export default function CaptionStyleEditor({ style, onChange, disabled }) {
  const update = (key, value) => {
    onChange({ ...style, [key]: value });
  };

  return (
    <div className="border border-gray-200 rounded-lg p-3 space-y-3">
      <p className="text-sm font-medium text-gray-700">Caption Style</p>

      {/* Font Family */}
      <div className="flex items-center gap-3">
        <span className="text-xs text-gray-500 w-16">Font</span>
        <select
          value={style.font_family}
          onChange={(e) => update("font_family", e.target.value)}
          disabled={disabled}
          className="text-sm bg-white border border-gray-300 rounded px-2 py-1 text-gray-700 focus:outline-none focus:border-blue-500 disabled:opacity-50"
        >
          {FONT_OPTIONS.map((f) => (
            <option key={f.value} value={f.value}>
              {f.label}
            </option>
          ))}
        </select>
      </div>

      {/* Font Size */}
      <div className="flex items-center gap-3">
        <span className="text-xs text-gray-500 w-16">Size</span>
        <ToggleGroup
          options={SIZE_OPTIONS}
          value={style.font_size}
          onChange={(v) => update("font_size", v)}
          disabled={disabled}
        />
      </div>

      {/* Font Color */}
      <div className="flex items-center gap-3">
        <span className="text-xs text-gray-500 w-16">Color</span>
        <div className="flex items-center gap-1.5">
          {COLOR_PRESETS.map((c) => (
            <button
              key={c}
              type="button"
              onClick={() => update("font_color", c)}
              disabled={disabled}
              className={`w-6 h-6 rounded-full border-2 transition-all ${
                style.font_color === c ? "border-blue-500 scale-110" : "border-gray-300"
              } disabled:opacity-50`}
              style={{ backgroundColor: c }}
            />
          ))}
          <input
            type="text"
            value={style.font_color}
            onChange={(e) => update("font_color", e.target.value)}
            disabled={disabled}
            className="w-20 text-xs bg-white border border-gray-300 rounded px-2 py-1 text-gray-700 focus:outline-none focus:border-blue-500 disabled:opacity-50"
            placeholder="#FFFFFF"
          />
        </div>
      </div>

      {/* Outline Style */}
      <div className="flex items-center gap-3">
        <span className="text-xs text-gray-500 w-16">Outline</span>
        <ToggleGroup
          options={OUTLINE_OPTIONS}
          value={style.outline_style}
          onChange={(v) => update("outline_style", v)}
          disabled={disabled}
        />
      </div>

      {/* Position */}
      <div className="flex items-center gap-3">
        <span className="text-xs text-gray-500 w-16">Position</span>
        <ToggleGroup
          options={POSITION_OPTIONS}
          value={style.position}
          onChange={(v) => update("position", v)}
          disabled={disabled}
        />
      </div>

      {/* Animation */}
      <div className="flex items-center gap-3">
        <span className="text-xs text-gray-500 w-16">Animation</span>
        <ToggleGroup
          options={ANIMATION_OPTIONS}
          value={style.animation}
          onChange={(v) => update("animation", v)}
          disabled={disabled}
        />
      </div>
    </div>
  );
}

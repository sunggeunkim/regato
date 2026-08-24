import { DEFAULT_CAPTION_STYLE } from "../captionStyle";

const FONT_OPTIONS = [
  { value: "auto", label: "Auto (CJK-aware)" },
  { value: "Arial", label: "Arial" },
  { value: "Impact", label: "Impact" },
  { value: "Helvetica", label: "Helvetica" },
  { value: "Georgia", label: "Georgia" },
  { value: "Courier New", label: "Courier New" },
  // Korean fonts
  { value: "Noto Sans KR", label: "Noto Sans KR (Korean)" },
  { value: "Noto Serif KR", label: "Noto Serif KR (Korean)" },
  { value: "Nanum Gothic", label: "Nanum Gothic (Korean)" },
  { value: "Nanum Myeongjo", label: "Nanum Myeongjo (Korean)" },
  { value: "Nanum Pen Script", label: "Nanum Pen Script (Korean)" },
  { value: "Nanum Brush Script", label: "Nanum Brush Script (Korean)" },
  { value: "Nanum Gothic Coding", label: "Nanum Gothic Coding (Korean)" },
  { value: "Malgun Gothic", label: "Malgun Gothic (Korean)" },
  { value: "Gulim", label: "Gulim (Korean)" },
  { value: "Dotum", label: "Dotum (Korean)" },
  { value: "Batang", label: "Batang (Korean)" },
  { value: "Gungsuh", label: "Gungsuh (Korean)" },
  { value: "Black Han Sans", label: "Black Han Sans (Korean)" },
  { value: "Do Hyeon", label: "Do Hyeon (Korean)" },
  { value: "Jua", label: "Jua (Korean)" },
  { value: "Gamja Flower", label: "Gamja Flower (Korean)" },
  { value: "Cute Font", label: "Cute Font (Korean)" },
  { value: "Dokdo", label: "Dokdo (Korean)" },
  { value: "East Sea Dokdo", label: "East Sea Dokdo (Korean)" },
  { value: "Gothic A1", label: "Gothic A1 (Korean)" },
  { value: "Gugi", label: "Gugi (Korean)" },
  { value: "Hi Melody", label: "Hi Melody (Korean)" },
  { value: "Kirang Haerang", label: "Kirang Haerang (Korean)" },
  { value: "Poor Story", label: "Poor Story (Korean)" },
  { value: "Single Day", label: "Single Day (Korean)" },
  { value: "Song Myung", label: "Song Myung (Korean)" },
  { value: "Stylish", label: "Stylish (Korean)" },
  { value: "Sunflower", label: "Sunflower (Korean)" },
  { value: "Yeon Sung", label: "Yeon Sung (Korean)" },
];

const SIZE_OPTIONS = ["small", "medium", "large"];
const POSITION_OPTIONS = ["top", "center", "bottom", "custom"];
const OUTLINE_OPTIONS = ["none", "outline", "shadow", "both"];
const ANIMATION_OPTIONS = ["karaoke", "pop", "none"];

const COLOR_PRESETS = [
  "#FFFFFF", "#FFFF00", "#00FF00", "#FF6B6B", "#00D4FF", "#FF69B4",
];

const BACKGROUND_COLOR_PRESETS = [
  "#00000000", // Transparent
  "#000000", // Black
  "#FFFFFF", // White
  "#FFFF00", // Yellow
  "#FF69B4", // Pink
  "#FF6B6B", // Red
  "#00D4FF", // Blue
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
          title="Choose font for captions (Auto detects Korean fonts automatically)"
        >
          {FONT_OPTIONS.map((f) => (
            <option key={f.value} value={f.value}>
              {f.label}
            </option>
          ))}
        </select>
      </div>

      {/* Font Size */}
      <div className="flex items-center gap-3" title="Set caption font size">
        <span className="text-xs text-gray-500 w-16">Size</span>
        <ToggleGroup
          options={SIZE_OPTIONS}
          value={style.font_size || DEFAULT_CAPTION_STYLE.font_size}
          onChange={(v) => update("font_size", v)}
          disabled={disabled}
        />
      </div>

      {/* Font Color */}
      <div className="flex items-center gap-3" title="Set text color for captions">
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
      <div className="flex items-center gap-3" title="Add outline or shadow to make text more readable">
        <span className="text-xs text-gray-500 w-16">Outline</span>
        <ToggleGroup
          options={OUTLINE_OPTIONS}
          value={style.outline_style}
          onChange={(v) => update("outline_style", v)}
          disabled={disabled}
        />
      </div>

      {/* Position */}
      <div className="flex items-center gap-3" title="Set vertical position of captions on screen">
        <span className="text-xs text-gray-500 w-16">Position</span>
        <ToggleGroup
          options={POSITION_OPTIONS}
          value={style.position}
          onChange={(v) => update("position", v)}
          disabled={disabled}
        />
      </div>

      {style.position === "custom" && (
        <div
          className="flex items-center gap-3 pl-16"
          title="Distance of caption from the bottom edge of the video (1080x1920)"
        >
          <span className="text-xs text-gray-500">px from bottom</span>
          <input
            type="number"
            min="0"
            max="1920"
            step="10"
            value={style.position_offset_px ?? 210}
            onChange={(e) =>
              update("position_offset_px", parseInt(e.target.value, 10) || 0)
            }
            disabled={disabled}
            className="w-24 text-xs bg-white border border-gray-300 rounded px-2 py-1 text-gray-700 focus:outline-none focus:border-blue-500 disabled:opacity-50"
          />
        </div>
      )}

      {/* Animation */}
      <div className="flex items-center gap-3" title="Choose how words appear (karaoke = highlight as spoken, pop = scale up, none = static)">
        <span className="text-xs text-gray-500 w-16">Animation</span>
        <ToggleGroup
          options={ANIMATION_OPTIONS}
          value={style.animation}
          onChange={(v) => update("animation", v)}
          disabled={disabled}
        />
      </div>

      {/* Background Color */}
      <div className="flex items-center gap-3" title="Set background color behind caption text">
        <span className="text-xs text-gray-500 w-16">BG Color</span>
        <div className="flex items-center gap-1.5">
          {BACKGROUND_COLOR_PRESETS.map((c) => (
            <button
              key={c}
              type="button"
              onClick={() => update("background_color", c)}
              disabled={disabled}
              className={`w-6 h-6 rounded border-2 transition-all ${
                style.background_color === c ? "border-blue-500 scale-110" : "border-gray-300"
              } disabled:opacity-50`}
              style={{ backgroundColor: c === "#00000000" ? "transparent" : c }}
              title={c === "#00000000" ? "Transparent" : c}
            >
              {c === "#00000000" && <span className="text-xs">∅</span>}
            </button>
          ))}
          <input
            type="text"
            value={style.background_color || "#00000000"}
            onChange={(e) => update("background_color", e.target.value)}
            disabled={disabled}
            className="w-24 text-xs bg-white border border-gray-300 rounded px-2 py-1 text-gray-700 focus:outline-none focus:border-blue-500 disabled:opacity-50"
            placeholder="#000000"
          />
        </div>
      </div>

      {/* Background Opacity */}
      <div className="flex items-center gap-3" title="Adjust transparency of background (0% = transparent, 100% = solid)">
        <span className="text-xs text-gray-500 w-16">BG Opacity</span>
        <input
          type="range"
          min="0"
          max="1"
          step="0.1"
          value={style.background_opacity ?? 0.8}
          onChange={(e) => update("background_opacity", parseFloat(e.target.value))}
          disabled={disabled}
          className="flex-1"
        />
        <span className="text-xs text-gray-600 w-8">
          {Math.round((style.background_opacity ?? 0.8) * 100)}%
        </span>
      </div>
    </div>
  );
}

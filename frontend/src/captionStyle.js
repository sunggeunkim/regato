/**
 * The caption style a clip gets when nobody has chosen one.
 *
 * It has to match `CaptionStyle` in `backend/app/models.py` and the fallbacks
 * in `backend/app/services/captioner.py`: this object is what the editor shows
 * and sends, and those are what actually get drawn on the video. A default
 * that differs between the two shows a person one caption and renders another.
 */
export const DEFAULT_CAPTION_STYLE = {
  font_family: "auto",
  font_size: "large",
  font_color: "#FFFFFF",
  outline_style: "both",
  position: "bottom",
  animation: "karaoke",
  background_color: "#000000",
  background_opacity: 0.8,
};

const PREVIEW_FONT_SIZES = { small: "0.95rem", medium: "1.2rem", large: "1.5rem" };

/**
 * The size the caption overlay is drawn at over the video in the editor.
 *
 * It approximates what the render will do, so a style that names no size has
 * to preview at the same default the render will fall back to.
 */
export function previewFontSize(style) {
  return (
    PREVIEW_FONT_SIZES[style?.font_size] ||
    PREVIEW_FONT_SIZES[DEFAULT_CAPTION_STYLE.font_size]
  );
}

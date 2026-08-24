import { describe, it, expect } from "vitest";
import { DEFAULT_CAPTION_STYLE, previewFontSize } from "./captionStyle";

describe("DEFAULT_CAPTION_STYLE", () => {
  it("is large, the same size the backend renders when nothing is said", () => {
    expect(DEFAULT_CAPTION_STYLE.font_size).toBe("large");
  });
});

describe("previewFontSize", () => {
  it("gives each named size its own preview size", () => {
    expect(previewFontSize({ font_size: "small" })).toBe("0.95rem");
    expect(previewFontSize({ font_size: "medium" })).toBe("1.2rem");
    expect(previewFontSize({ font_size: "large" })).toBe("1.5rem");
  });

  it("previews a style with no size at the default one", () => {
    expect(previewFontSize({})).toBe(previewFontSize(DEFAULT_CAPTION_STYLE));
    expect(previewFontSize(undefined)).toBe(previewFontSize(DEFAULT_CAPTION_STYLE));
  });
});

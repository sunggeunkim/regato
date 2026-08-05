import { describe, it, expect } from "vitest";

import { STEPS, resolveStepIndex } from "./jobProgressSteps";

describe("resolveStepIndex", () => {
  it("finds a step that has a bead of its own", () => {
    expect(resolveStepIndex("download")).toBe(0);
    expect(resolveStepIndex("export")).toBe(STEPS.length - 1);
  });

  it("holds the last bead through a sub-step the bar has no bead for", () => {
    // What the renderer actually emits between captioning and exporting.
    const captionIdx = resolveStepIndex("caption");
    for (const sub of ["merging", "mixing", "overlays", "preview"]) {
      expect(resolveStepIndex(sub, captionIdx)).toBe(captionIdx);
    }
  });

  it("does not go backwards while a sub-step runs", () => {
    let idx = -1;
    const reported = [
      "download", "transcribe", "analyze", "extract", "crop", "caption",
      "merging", "mixing", "overlays", "preview", "export_start", "export",
    ];
    const seen = reported.map((step) => (idx = resolveStepIndex(step, idx)));

    for (let i = 1; i < seen.length; i++) {
      expect(seen[i]).toBeGreaterThanOrEqual(seen[i - 1]);
    }
    expect(seen.at(-1)).toBe(STEPS.length - 1);
  });

  it("reports nothing reached before a recognised step arrives", () => {
    expect(resolveStepIndex("preview")).toBe(-1);
  });
});

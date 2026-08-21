import { describe, expect, it } from "vitest";

import { pickerStartsOn } from "./analysisModel";

const CATALOGUE = [
  { id: "fast", label: "Fast", blurb: "Quick." },
  { id: "thorough", label: "Thorough", blurb: "Slow." },
];

describe("pickerStartsOn", () => {
  it("starts on the model the job recorded", () => {
    expect(pickerStartsOn("thorough", CATALOGUE, "fast")).toBe("thorough");
  });

  it("starts on the catalogue's default when the job recorded nothing", () => {
    // Every job made before the choice existed is this one, and so is every
    // manual and merge job. Left empty, the picker's own button is disabled
    // while the box visibly shows a model - unusable, with nothing said.
    expect(pickerStartsOn(null, CATALOGUE, "fast")).toBe("fast");
    expect(pickerStartsOn("", CATALOGUE, "fast")).toBe("fast");
  });

  it("abandons a model that is no longer offered", () => {
    // The case the plain-retry refusal sends people here to fix. Starting on
    // the withdrawn model would make the panel's own default press fail with
    // the very refusal it exists to resolve.
    expect(pickerStartsOn("withdrawn", CATALOGUE, "fast")).toBe("fast");
  });

  it("falls back to the first option when the default is missing too", () => {
    expect(pickerStartsOn("withdrawn", CATALOGUE, "also-gone")).toBe("fast");
    expect(pickerStartsOn(null, CATALOGUE, undefined)).toBe("fast");
  });

  it("has nothing to offer before the catalogue arrives", () => {
    expect(pickerStartsOn("thorough", [], "fast")).toBe("");
  });
});

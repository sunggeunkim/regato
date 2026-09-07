import { describe, expect, it } from "vitest";

import { pickerStartsOn } from "./analysisModel";

const CATALOGUE = [
  { id: "en", label: "English" },
  { id: "ko", label: "Korean" },
];

describe("caption language picker", () => {
  it("starts on the language the job recorded", () => {
    expect(pickerStartsOn("en", CATALOGUE, "ko")).toBe("en");
  });

  it("starts on Korean when nothing was recorded", () => {
    expect(pickerStartsOn(null, CATALOGUE, "ko")).toBe("ko");
    expect(pickerStartsOn("", CATALOGUE, "ko")).toBe("ko");
  });

  it("abandons a language that is no longer offered", () => {
    expect(pickerStartsOn("fr", CATALOGUE, "ko")).toBe("ko");
  });
});

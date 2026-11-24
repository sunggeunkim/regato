import { describe, expect, it } from "vitest";

import { isSafeReturnPath, rememberReturnPath, takeReturnPath } from "./returnPath";

// The slice of the Web Storage interface the module uses, over a Map, so a test
// sees what sessionStorage would hold.
function memoryStorage() {
  const items = new Map();
  return {
    getItem: (key) => (items.has(key) ? items.get(key) : null),
    setItem: (key, value) => items.set(key, String(value)),
    removeItem: (key) => items.delete(key),
  };
}

describe("takeReturnPath", () => {
  it("hands back the remembered path once, so a later sign-in lands on the dashboard", () => {
    const storage = memoryStorage();
    rememberReturnPath(storage, "/jobs/j1/clips/c2");

    expect(takeReturnPath(storage)).toBe("/jobs/j1/clips/c2");
    expect(takeReturnPath(storage)).toBe(null);
  });

  it("refuses a remembered path that would leave the app", () => {
    const storage = memoryStorage();
    rememberReturnPath(storage, "//evil.example/");

    expect(takeReturnPath(storage)).toBe(null);
  });

  it("has nothing to hand back when nothing was remembered", () => {
    expect(takeReturnPath(memoryStorage())).toBe(null);
  });
});

describe("isSafeReturnPath", () => {
  it("accepts a path inside the app, query string included", () => {
    expect(isSafeReturnPath("/jobs/j1/clips/c2?tab=clips")).toBe(true);
  });

  it.each([
    ["a protocol-relative URL", "//evil.example/jobs"],
    ["a full URL", "https://evil.example/jobs"],
    ["a script URL", "javascript:alert(1)"],
    ["a relative path", "jobs/j1"],
    // Browsers read a backslash in a URL as a slash, so this is //evil.example.
    ["a backslash that a browser reads as a second slash", "/\\evil.example"],
    // Browsers strip tabs and newlines out of a URL, which also leaves //.
    ["a tab hiding a second slash", "/\t/evil.example"],
  ])("refuses %s", (_, path) => {
    expect(isSafeReturnPath(path)).toBe(false);
  });
});

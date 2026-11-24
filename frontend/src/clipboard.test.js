import { describe, expect, it } from "vitest";

import { copyText } from "./clipboard";

describe("copyText", () => {
  it("reports success once the clipboard has taken the text", async () => {
    const written = [];
    const clipboard = { writeText: async (text) => written.push(text) };

    await expect(copyText(clipboard, "https://regamoment.com/jobs/j1/clips/c2")).resolves.toBe(true);
    expect(written).toEqual(["https://regamoment.com/jobs/j1/clips/c2"]);
  });

  it("reports failure when the browser refuses the write", async () => {
    const clipboard = {
      writeText: async () => {
        throw new DOMException("Write permission denied.", "NotAllowedError");
      },
    };

    await expect(copyText(clipboard, "x")).resolves.toBe(false);
  });

  // navigator.clipboard is undefined on a page not served over HTTPS.
  it("reports failure when there is no clipboard to write to", async () => {
    await expect(copyText(undefined, "x")).resolves.toBe(false);
  });
});

import { describe, it, expect } from "vitest";
import { pageChunk } from "./pageChunk";

describe("pageChunk", () => {
  it("has no component until it is loaded", () => {
    const chunk = pageChunk(async () => ({ default: "Page" }));
    expect(chunk.component).toBe(null);
  });

  it("hands back the module's default export", async () => {
    const chunk = pageChunk(async () => ({ default: "Page" }));
    expect(await chunk.load()).toBe("Page");
    expect(chunk.component).toBe("Page");
  });

  it("imports once however many callers ask", async () => {
    let imports = 0;
    const chunk = pageChunk(async () => {
      imports += 1;
      return { default: "Page" };
    });
    await Promise.all([chunk.load(), chunk.load(), chunk.load()]);
    await chunk.load();
    expect(imports).toBe(1);
  });

  it("shares the one request between a preload and the render that wants it", async () => {
    // The preload fires before anything renders; the component that needs the
    // page asks again a moment later. Both must be the same request in flight.
    let resolve;
    let imports = 0;
    const chunk = pageChunk(() => {
      imports += 1;
      return new Promise((r) => (resolve = r));
    });
    const preload = chunk.load();
    const wanted = chunk.load();
    resolve({ default: "Page" });
    expect(await preload).toBe("Page");
    expect(await wanted).toBe("Page");
    expect(imports).toBe(1);
  });
});

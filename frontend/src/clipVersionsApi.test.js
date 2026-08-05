import { describe, it, expect, afterEach, vi } from "vitest";
import { getVersionsForClips, getClipVersions } from "./api";

/**
 * A page of clip cards asks for its versions once, not once per card.
 *
 * Every ClipCard needs its clip's saved versions, and a card that fetches its
 * own turns a twenty-clip job page into twenty authenticated requests fired
 * the moment the list mounts - each paying an auth check, a clip fetch and an
 * access decision to read one small document. These pin the request the page
 * makes instead.
 */

const originalFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = originalFetch;
  vi.restoreAllMocks();
});

function stubFetch(body = { clips: {} }) {
  const calls = [];
  globalThis.fetch = (url, init) => {
    calls.push(url);
    return Promise.resolve({ ok: true, status: 200, json: async () => body });
  };
  return calls;
}

describe("getVersionsForClips", () => {
  it("names every clip in one request", async () => {
    const calls = stubFetch();
    await getVersionsForClips(["a", "b", "c"]);
    expect(calls).toEqual(["/api/clips/versions?ids=a,b,c"]);
  });

  it("makes one request however long the list is", async () => {
    const calls = stubFetch();
    const ids = Array.from({ length: 20 }, (_, i) => `clip-${i}`);
    await getVersionsForClips(ids);
    expect(calls.length).toBe(1);
    for (const id of ids) expect(calls[0]).toContain(id);
  });

  it("escapes an id rather than letting it end the list", async () => {
    const calls = stubFetch();
    await getVersionsForClips(["a,b", "c"]);
    expect(calls[0]).toBe("/api/clips/versions?ids=a%2Cb,c");
  });

  it("answers the map the caller indexes by clip id", async () => {
    stubFetch({ clips: { a: { versions: [{ name: "Original" }], active_version: "Original" } } });
    const data = await getVersionsForClips(["a"]);
    expect(data.clips.a.active_version).toBe("Original");
  });

  it("raises on a refused batch rather than answering an empty page", async () => {
    globalThis.fetch = () => Promise.resolve({ ok: false, status: 400, json: async () => ({}) });
    await expect(getVersionsForClips(["a"])).rejects.toThrow(/400/);
  });

  it("leaves the single-clip request alone, which a card still uses to reload", async () => {
    const calls = stubFetch({ versions: [], active_version: null });
    await getClipVersions("solo");
    expect(calls).toEqual(["/api/clips/solo/versions"]);
  });
});

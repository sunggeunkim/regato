import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { uploadStore } from "./uploadStore";

/** A localStorage that works, or refuses to write, on demand. */
function fakeStorage({ refuseWrites = false } = {}) {
  const map = new Map();
  return {
    map,
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => {
      if (refuseWrites) throw new Error("QuotaExceededError");
      map.set(k, v);
    },
    removeItem: (k) => map.delete(k),
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  uploadStore.remove("k");
});

describe("remembering an upload", () => {
  it("keeps it where a reload can find it again", () => {
    vi.stubGlobal("localStorage", fakeStorage());

    uploadStore.set("k", { uploadId: "u-1" });

    expect(uploadStore.get("k")).toEqual({ uploadId: "u-1" });
  });

  it("still remembers it when the browser refuses to write", () => {
    // Private browsing and a full quota both throw on write. Falling back to
    // memory is pointless unless reads consult it too: without this the
    // fallback is write-only, and a resume in the same page session starts a
    // whole second upload of a file already going up.
    vi.stubGlobal("localStorage", fakeStorage({ refuseWrites: true }));

    uploadStore.set("k", { uploadId: "u-1" });

    expect(uploadStore.get("k")).toEqual({ uploadId: "u-1" });
  });

  it("works with no localStorage at all", () => {
    vi.stubGlobal("localStorage", undefined);

    uploadStore.set("k", { uploadId: "u-1" });

    expect(uploadStore.get("k")).toEqual({ uploadId: "u-1" });
  });

  it("forgets it on both sides, so a stale copy cannot come back", () => {
    vi.stubGlobal("localStorage", fakeStorage({ refuseWrites: true }));
    uploadStore.set("k", { uploadId: "u-1" });

    uploadStore.remove("k");

    expect(uploadStore.get("k")).toBeUndefined();
  });

  it("says nothing rather than throwing on a corrupted entry", () => {
    const storage = fakeStorage();
    storage.map.set("k", "{ not json");
    vi.stubGlobal("localStorage", storage);

    expect(uploadStore.get("k")).toBeUndefined();
  });
});

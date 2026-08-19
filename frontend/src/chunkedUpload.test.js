import { describe, expect, it, vi } from "vitest";

import { forgetUpload, nextChunk, resumeKey, runChunkedUpload } from "./chunkedUpload";

// A stand-in for a File. Only .size, .name and .slice are ever touched, so a
// plain object does, and the whole thing runs without jsdom.
const fileOf = (size, name = "sermon.mp4", lastModified = 111) => ({
  name,
  size,
  lastModified,
  slice: (start, end) => ({ start, end, size: end - start }),
});

/** A server that accepts everything in order, recording what it was sent. */
function fakeApi({ chunkSize = 10, existing = null } = {}) {
  const state = { received: 0, size: 0, id: "u-1" };
  const sent = [];
  return {
    sent,
    state,
    begin: vi.fn(async ({ size_bytes }) => {
      state.size = size_bytes;
      state.received = 0;
      return { upload_id: state.id, received_bytes: 0, chunk_size: chunkSize };
    }),
    probe: vi.fn(async (id) => {
      if (!existing) throw Object.assign(new Error("gone"), { status: 404 });
      return { upload_id: id, chunk_size: chunkSize, ...existing };
    }),
    send: vi.fn(async (id, offset, blob) => {
      sent.push({ id, offset, start: blob.start, end: blob.end });
      state.received = blob.end;
      return { received_bytes: state.received };
    }),
    discard: vi.fn(async () => {}),
  };
}

const storeOf = (initial = {}) => {
  const map = new Map(Object.entries(initial));
  return {
    map,
    get: (k) => map.get(k),
    set: (k, v) => map.set(k, v),
    remove: (k) => map.delete(k),
  };
};

describe("planning the pieces", () => {
  it("walks the file in chunk-sized steps", () => {
    expect(nextChunk({ size: 100, offset: 0, chunkSize: 30 })).toEqual({ start: 0, end: 30 });
    expect(nextChunk({ size: 100, offset: 30, chunkSize: 30 })).toEqual({ start: 30, end: 60 });
  });

  it("makes the last piece short rather than reading past the end", () => {
    expect(nextChunk({ size: 100, offset: 90, chunkSize: 30 })).toEqual({ start: 90, end: 100 });
  });

  it("says there is nothing left once the end is reached", () => {
    expect(nextChunk({ size: 100, offset: 100, chunkSize: 30 })).toBeNull();
  });
});

describe("recognising a file again", () => {
  it("keys on what a browser can still tell about a re-picked file", () => {
    // A page that reloaded cannot re-open a File on its own, so the user picks
    // it again and this is what decides it is the same one.
    const key = resumeKey(fileOf(500), "proj-1");

    expect(resumeKey(fileOf(500), "proj-1")).toBe(key);
    expect(resumeKey(fileOf(501), "proj-1")).not.toBe(key);
    expect(resumeKey(fileOf(500, "other.mp4"), "proj-1")).not.toBe(key);
    expect(resumeKey(fileOf(500, "sermon.mp4", 222), "proj-1")).not.toBe(key);
    expect(resumeKey(fileOf(500), "proj-2")).not.toBe(key);
  });
});

describe("sending a file in pieces", () => {
  it("sends every byte exactly once, in order", async () => {
    const api = fakeApi({ chunkSize: 10 });
    const file = fileOf(25);

    const result = await runChunkedUpload(file, { projectId: "p", api, store: storeOf() });

    expect(result.uploadId).toBe("u-1");
    expect(api.sent.map((c) => [c.start, c.end])).toEqual([
      [0, 10],
      [10, 20],
      [20, 25],
    ]);
  });

  it("uses the chunk size the server asked for, not its own", async () => {
    // So changing it needs no new frontend build.
    const api = fakeApi({ chunkSize: 7 });

    await runChunkedUpload(fileOf(20), { projectId: "p", api, store: storeOf(), chunkSize: 999 });

    expect(api.sent.map((c) => c.end - c.start)).toEqual([7, 7, 6]);
  });

  it("reports progress that only ever moves forward and ends at the end", async () => {
    const api = fakeApi({ chunkSize: 10 });
    const seen = [];

    await runChunkedUpload(fileOf(25), {
      projectId: "p",
      api,
      store: storeOf(),
      onProgress: (f) => seen.push(f),
    });

    expect(seen[seen.length - 1]).toBe(1);
    expect([...seen].sort((a, b) => a - b)).toEqual(seen);
  });
});

describe("picking up where it left off", () => {
  it("carries on from the offset the server reports", async () => {
    const api = fakeApi({ chunkSize: 10, existing: { size_bytes: 25, received_bytes: 20 } });
    const store = storeOf({ [resumeKey(fileOf(25), "p")]: { uploadId: "u-old", size: 25 } });

    await runChunkedUpload(fileOf(25), { projectId: "p", api, store });

    // Only the tail is sent again, and nothing is begun afresh.
    expect(api.begin).not.toHaveBeenCalled();
    expect(api.sent.map((c) => [c.start, c.end])).toEqual([[20, 25]]);
  });

  it("starts afresh when the remembered upload is gone", async () => {
    const api = fakeApi({ chunkSize: 10 }); // probe throws 404
    const key = resumeKey(fileOf(15), "p");
    const store = storeOf({ [key]: { uploadId: "u-swept", size: 15 } });

    await runChunkedUpload(fileOf(15), { projectId: "p", api, store });

    expect(api.begin).toHaveBeenCalled();
    expect(api.sent.map((c) => [c.start, c.end])).toEqual([[0, 10], [10, 15]]);
  });

  it("refuses to resume onto a different file of the same name", async () => {
    // The stored id is for a 25-byte video; this one is 40. Resuming would
    // splice two recordings together.
    const api = fakeApi({ chunkSize: 10, existing: { size_bytes: 25, received_bytes: 20 } });
    const store = storeOf({ [resumeKey(fileOf(40), "p")]: { uploadId: "u-old", size: 40 } });

    await runChunkedUpload(fileOf(40), { projectId: "p", api, store });

    expect(api.begin).toHaveBeenCalled();
  });

  it("still remembers the upload after the last chunk, until a job exists", async () => {
    // Sending every byte is not the end of it: the job is created in a second
    // request, and that one can fail. Forgetting here would mean a file that
    // is already whole on the server gets uploaded again from nothing.
    const store = storeOf();
    const file = fileOf(15);

    await runChunkedUpload(file, { projectId: "p", api: fakeApi({ chunkSize: 10 }), store });

    expect(store.get(resumeKey(file, "p"))).toMatchObject({ uploadId: "u-1" });
  });

  it("does not begin again when a finished upload is retried", async () => {
    // The case that matters: every byte went, the job creation failed, the
    // user presses the button again.
    const api = fakeApi({ chunkSize: 10, existing: { size_bytes: 15, received_bytes: 15 } });
    const file = fileOf(15);
    const store = storeOf({ [resumeKey(file, "p")]: { uploadId: "u-1", size: 15 } });

    const result = await runChunkedUpload(file, { projectId: "p", api, store });

    expect(api.begin).not.toHaveBeenCalled();
    expect(api.send).not.toHaveBeenCalled();
    expect(result.uploadId).toBe("u-1");
  });

  it("is forgotten once the caller says the job exists", () => {
    const store = storeOf();
    const file = fileOf(15);
    store.set(resumeKey(file, "p"), { uploadId: "u-1", size: 15 });

    forgetUpload(file, "p", store);

    expect(store.map.size).toBe(0);
  });
});

describe("a chunk whose answer went missing", () => {
  it("treats a refusal saying the bytes already landed as progress", async () => {
    // The server appended and the reply never arrived. Sending it again must
    // not start the whole transfer over.
    const api = fakeApi({ chunkSize: 10 });
    let first = true;
    api.send = vi.fn(async (id, offset, blob) => {
      if (first) {
        first = false;
        throw Object.assign(new Error("conflict"), {
          status: 409,
          body: { received_bytes: 10 },
        });
      }
      return { received_bytes: blob.end };
    });

    await runChunkedUpload(fileOf(20), { projectId: "p", api, store: storeOf() });

    // Two calls: the one that seemed to fail, then the rest of the file.
    expect(api.send).toHaveBeenCalledTimes(2);
    expect(api.send.mock.calls[1][1]).toBe(10);
  });

  it("gives up rather than looping when a refusal makes no progress", async () => {
    const api = fakeApi({ chunkSize: 10 });
    api.send = vi.fn(async () => {
      throw Object.assign(new Error("stuck"), { status: 409, body: { received_bytes: 0 } });
    });

    await expect(
      runChunkedUpload(fileOf(20), { projectId: "p", api, store: storeOf() })
    ).rejects.toThrow();
  });
});

describe("stopping", () => {
  it("stops between chunks when cancelled and keeps the upload for later", async () => {
    const api = fakeApi({ chunkSize: 10 });
    const controller = new AbortController();
    api.send = vi.fn(async (id, offset, blob) => {
      controller.abort();
      return { received_bytes: blob.end };
    });
    const store = storeOf();

    await expect(
      runChunkedUpload(fileOf(50), {
        projectId: "p",
        api,
        store,
        signal: controller.signal,
      })
    ).rejects.toMatchObject({ name: "AbortError" });

    // One chunk went, and the id is kept so Resume can carry on.
    expect(api.send).toHaveBeenCalledTimes(1);
    expect(store.map.size).toBe(1);
  });

  it("does not begin anything when already cancelled", async () => {
    const api = fakeApi();
    const controller = new AbortController();
    controller.abort();

    await expect(
      runChunkedUpload(fileOf(50), {
        projectId: "p",
        api,
        store: storeOf(),
        signal: controller.signal,
      })
    ).rejects.toMatchObject({ name: "AbortError" });
    expect(api.begin).not.toHaveBeenCalled();
  });
});

describe("refusing to spin", () => {
  it("stops when the server accepts a chunk but the offset does not move", async () => {
    // A 200 that leaves the offset where it was is not progress, and sending
    // the same chunk again would get the same answer forever.
    const api = fakeApi({ chunkSize: 10 });
    api.send = vi.fn(async () => ({ received_bytes: 0 }));

    await expect(
      runChunkedUpload(fileOf(30), { projectId: "p", api, store: storeOf() })
    ).rejects.toThrow();
    expect(api.send).toHaveBeenCalledTimes(1);
  });

  it("keeps the remembered upload when the probe fails for any reason but 404", async () => {
    // A 500 or a dropped connection says nothing about whether the bytes are
    // still there. Starting again would re-send the whole file.
    const api = fakeApi({ chunkSize: 10 });
    api.probe = vi.fn(async () => {
      throw Object.assign(new Error("server fell over"), { status: 500 });
    });
    const file = fileOf(30);
    const key = resumeKey(file, "p");
    const store = storeOf({ [key]: { uploadId: "u-1", size: 30 } });

    await expect(
      runChunkedUpload(file, { projectId: "p", api, store })
    ).rejects.toThrow("server fell over");

    expect(api.begin).not.toHaveBeenCalled();
    expect(store.get(key)).toMatchObject({ uploadId: "u-1" });
  });
});

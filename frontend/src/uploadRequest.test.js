import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { putBlobWithProgress } from "./uploadRequest";

// A stand-in XMLHttpRequest that records what was asked of it and lets a test
// play the server's side: fire progress, answer, fail, or acknowledge abort.
class FakeXHR {
  static sent = [];

  constructor() {
    this.upload = {};
    this.status = 0;
    this.responseText = "";
  }

  open(method, url) {
    this.method = method;
    this.url = url;
  }

  send(body) {
    this.body = body;
    FakeXHR.sent.push(this);
  }

  abort() {
    this.aborted = true;
    this.onabort?.();
  }

  respond(status, body) {
    this.status = status;
    this.responseText = JSON.stringify(body);
    this.onload?.();
  }
}

beforeEach(() => {
  FakeXHR.sent = [];
  vi.stubGlobal("XMLHttpRequest", FakeXHR);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("sending one chunk of a video", () => {
  it("PUTs the bytes to the offset it was given", async () => {
    const blob = { size: 42 };
    const pending = putBlobWithProgress("/api/uploads/u-1?offset=8192", blob);

    const [xhr] = FakeXHR.sent;
    expect(xhr.method).toBe("PUT");
    expect(xhr.url).toBe("/api/uploads/u-1?offset=8192");
    expect(xhr.body).toBe(blob);

    xhr.respond(200, { received_bytes: 8234 });
    await expect(pending).resolves.toEqual({ received_bytes: 8234 });
  });

  it("reports progress within the chunk", async () => {
    const seen = [];
    const pending = putBlobWithProgress("/api/uploads/u-1?offset=0", { size: 100 }, {
      onProgress: (fraction) => seen.push(fraction),
    });

    const [xhr] = FakeXHR.sent;
    xhr.upload.onprogress({ lengthComputable: true, loaded: 25, total: 100 });

    expect(seen).toEqual([0.25]);

    xhr.respond(200, { received_bytes: 100 });
    await pending;
  });

  it("hands back the server's offset when a chunk lands in the wrong place", async () => {
    // The caller has to be able to read this body, not just the message: it
    // is how a client that lost an answer discovers the chunk already landed
    // and carries on instead of starting again.
    const pending = putBlobWithProgress("/api/uploads/u-1?offset=999", { size: 10 });

    FakeXHR.sent[0].respond(409, {
      detail: "That chunk does not start where this upload ended",
      received_bytes: 4096,
    });

    await expect(pending).rejects.toMatchObject({
      status: 409,
      body: { received_bytes: 4096 },
    });
  });

  it("can be cancelled mid-chunk", async () => {
    const controller = new AbortController();
    const pending = putBlobWithProgress("/api/uploads/u-1?offset=0", { size: 10 }, {
      signal: controller.signal,
    });

    controller.abort();

    expect(FakeXHR.sent[0].aborted).toBe(true);
    await expect(pending).rejects.toMatchObject({ name: "AbortError" });
  });
});

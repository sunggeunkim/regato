import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { postFormWithProgress } from "./uploadRequest";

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

describe("posting a form with progress", () => {
  it("POSTs the form to the URL and resolves with the parsed JSON answer", async () => {
    const form = new FormData();
    const pending = postFormWithProgress("/api/jobs", form);

    const [xhr] = FakeXHR.sent;
    expect(xhr.method).toBe("POST");
    expect(xhr.url).toBe("/api/jobs");
    expect(xhr.body).toBe(form);

    xhr.respond(200, { job_id: "j-1" });
    await expect(pending).resolves.toEqual({ job_id: "j-1" });
  });

  it("reports upload progress as a fraction of the bytes sent", async () => {
    const seen = [];
    const pending = postFormWithProgress("/api/jobs", new FormData(), {
      onProgress: (fraction) => seen.push(fraction),
    });

    const [xhr] = FakeXHR.sent;
    xhr.upload.onprogress({ lengthComputable: true, loaded: 500, total: 2000 });
    xhr.upload.onprogress({ lengthComputable: true, loaded: 2000, total: 2000 });
    // Chunked bodies can arrive without a total; no number beats a wrong one.
    xhr.upload.onprogress({ lengthComputable: false, loaded: 2500 });

    expect(seen).toEqual([0.25, 1]);

    xhr.respond(200, { job_id: "j-1" });
    await pending;
  });

  it("aborts the request when the signal fires, rejecting as a cancellation", async () => {
    const controller = new AbortController();
    const pending = postFormWithProgress("/api/jobs", new FormData(), {
      signal: controller.signal,
    });

    controller.abort();

    const [xhr] = FakeXHR.sent;
    expect(xhr.aborted).toBe(true);
    await expect(pending).rejects.toMatchObject({ name: "AbortError" });
  });

  it("never starts the request when handed a signal already aborted", async () => {
    const controller = new AbortController();
    controller.abort();

    const pending = postFormWithProgress("/api/jobs", new FormData(), {
      signal: controller.signal,
    });

    expect(FakeXHR.sent).toEqual([]);
    await expect(pending).rejects.toMatchObject({ name: "AbortError" });
  });

  it("rejects a refusal with the server's own message, not a generic one", async () => {
    const pending = postFormWithProgress("/api/jobs", new FormData());

    FakeXHR.sent[0].respond(413, { detail: "File exceeds 2048 MB limit" });

    await expect(pending).rejects.toThrow("File exceeds 2048 MB limit");
  });

  it("rejects a refusal whose body is not JSON without masking the failure", async () => {
    const pending = postFormWithProgress("/api/jobs", new FormData());

    const [xhr] = FakeXHR.sent;
    xhr.status = 502;
    xhr.responseText = "<html>Bad Gateway</html>";
    xhr.onload();

    await expect(pending).rejects.toThrow("502");
  });

  it("rejects rather than hanging when a success answer is not JSON", async () => {
    // xhr.onload runs on the event loop, outside the promise executor's call
    // stack, so a throw there would settle nothing: the form would sit on
    // "Processing..." forever with no error and no way back but a reload.
    const pending = postFormWithProgress("/api/jobs", new FormData());

    const [xhr] = FakeXHR.sent;
    xhr.status = 200;
    xhr.responseText = "";
    xhr.onload();

    await expect(pending).rejects.toThrow();
  });

  it("rejects when the connection itself fails", async () => {
    const pending = postFormWithProgress("/api/jobs", new FormData());

    FakeXHR.sent[0].onerror();

    await expect(pending).rejects.toThrow();
  });
});

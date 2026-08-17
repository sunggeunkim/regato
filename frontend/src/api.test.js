import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { createJobFromURL } from "./api";

const answer = (status, body) => ({
  ok: status >= 200 && status < 300,
  status,
  json: async () => body,
  text: async () => JSON.stringify(body),
});

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("creating a job from a URL", () => {
  it("returns the job on success", async () => {
    fetch.mockResolvedValue(answer(200, { job_id: "j-1" }));

    await expect(createJobFromURL("https://youtu.be/abc")).resolves.toEqual({
      job_id: "j-1",
    });
  });

  it("throws the server's reason when the request is refused", async () => {
    // Without this the refusal body is returned as if it were a job, and the
    // caller navigates to a job id of `undefined` while showing no error.
    fetch.mockResolvedValue(answer(400, { detail: "Could not read that URL" }));

    await expect(createJobFromURL("not-a-url")).rejects.toThrow(
      "Could not read that URL"
    );
  });
});

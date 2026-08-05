import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, it, expect, beforeEach } from "vitest";
import {
  DEFAULT_CAPTION_STYLE,
  forgetAllJobWords,
  forgetJobWords,
  jobWords,
  loadClipEditorState,
} from "./clipEditorData";

const transcript = {
  segments: [
    { start: 0, end: 2, words: [w("one", 0, 1), w("two", 1, 2)] },
    { start: 2, end: 4, words: [w("three", 2, 3), w("four", 3, 4)] },
  ],
};

function w(word, start, end) {
  return { word, start, end };
}

function clip(overrides = {}) {
  return { id: "c1", job_id: "j1", start_time: 0, end_time: 2, ...overrides };
}

/** A fetcher that records its calls and resolves when told to. */
function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

beforeEach(() => {
  forgetAllJobWords();
});

describe("jobWords", () => {
  it("flattens the words out of a transcript's segments", async () => {
    const words = await jobWords("j1", async () => transcript);
    expect(words.map((x) => x.word)).toEqual(["one", "two", "three", "four"]);
  });

  it("reads a job's transcript once however many editors open", async () => {
    let asks = 0;
    const fetchTranscript = async () => {
      asks += 1;
      return transcript;
    };

    await jobWords("j1", fetchTranscript);
    await jobWords("j1", fetchTranscript);
    await jobWords("j1", fetchTranscript);

    expect(asks).toBe(1);
  });

  it("makes two cards opening at once share one request", async () => {
    let asks = 0;
    const gate = deferred();
    const fetchTranscript = () => {
      asks += 1;
      return gate.promise;
    };

    const both = Promise.all([
      jobWords("j1", fetchTranscript),
      jobWords("j1", fetchTranscript),
    ]);
    gate.resolve(transcript);
    const [a, b] = await both;

    expect(asks).toBe(1);
    expect(a).toBe(b);
  });

  it("keeps two jobs apart", async () => {
    const asked = [];
    const fetchTranscript = async (jobId) => {
      asked.push(jobId);
      return transcript;
    };

    await jobWords("j1", fetchTranscript);
    await jobWords("j2", fetchTranscript);

    expect(asked).toEqual(["j1", "j2"]);
  });

  it("re-reads a job whose transcript has been forgotten", async () => {
    let asks = 0;
    const fetchTranscript = async () => {
      asks += 1;
      return transcript;
    };

    await jobWords("j1", fetchTranscript);
    forgetJobWords("j1");
    await jobWords("j1", fetchTranscript);

    expect(asks).toBe(2);
  });

  it("does not remember a failed read", async () => {
    let asks = 0;
    const fetchTranscript = async () => {
      asks += 1;
      if (asks === 1) throw new Error("boom");
      return transcript;
    };

    await expect(jobWords("j1", fetchTranscript)).rejects.toThrow("boom");
    const words = await jobWords("j1", fetchTranscript);

    expect(asks).toBe(2);
    expect(words).toHaveLength(4);
  });
});

describe("loadClipEditorState", () => {
  it("asks for all three documents before any of them answers", async () => {
    const started = [];
    const gates = { job: deferred(), clip: deferred(), style: deferred() };

    const loading = loadClipEditorState(clip(), {
      fetchTranscript: () => {
        started.push("job");
        return gates.job.promise;
      },
      fetchClipTranscript: () => {
        started.push("clip");
        return gates.clip.promise;
      },
      fetchCaptionStyle: () => {
        started.push("style");
        return gates.style.promise;
      },
    });

    // Nothing has answered yet, and all three are already in flight. Serial
    // loading would have started only the first.
    await Promise.resolve();
    await Promise.resolve();
    expect(started.sort()).toEqual(["clip", "job", "style"]);

    gates.job.resolve(transcript);
    gates.clip.resolve({ words: [] });
    gates.style.resolve({ style: DEFAULT_CAPTION_STYLE, source: "job" });
    await loading;
  });

  it("hands back the job's words and the clip's style", async () => {
    const style = { ...DEFAULT_CAPTION_STYLE, font_color: "#FF0000" };
    const state = await loadClipEditorState(clip(), {
      fetchTranscript: async () => transcript,
      fetchClipTranscript: async () => ({ words: [] }),
      fetchCaptionStyle: async () => ({ style, source: "clip" }),
    });

    expect(state.words.map((x) => x.word)).toEqual(["one", "two", "three", "four"]);
    expect(state.style).toEqual(style);
    expect(state.styleSource).toBe("clip");
    expect(state.originalStyle).toEqual(style);
    expect(state.wordsError).toBeNull();
  });

  it("puts the clip's saved words back over the job's, in their places", async () => {
    const state = await loadClipEditorState(clip(), {
      fetchTranscript: async () => transcript,
      fetchClipTranscript: async () => ({ words: [w("ONE", 0, 1)] }),
      fetchCaptionStyle: async () => ({ style: DEFAULT_CAPTION_STYLE, source: "job" }),
    });

    // The clip covers 0-2s, so its two words stand aside for the one saved
    // word; the words beyond it are the job's own.
    expect(state.words.map((x) => x.word)).toEqual(["ONE", "three", "four"]);
  });

  it("uses the job's words as they are for a clip nobody has word-edited", async () => {
    const state = await loadClipEditorState(clip(), {
      fetchTranscript: async () => transcript,
      fetchClipTranscript: async () => {
        throw new Error("404");
      },
      fetchCaptionStyle: async () => ({ style: DEFAULT_CAPTION_STYLE, source: "job" }),
    });

    expect(state.words.map((x) => x.word)).toEqual(["one", "two", "three", "four"]);
    expect(state.wordsError).toBeNull();
  });

  it("falls back to the default style, with no source, when the clip has none", async () => {
    const state = await loadClipEditorState(clip(), {
      fetchTranscript: async () => transcript,
      fetchClipTranscript: async () => ({ words: [] }),
      fetchCaptionStyle: async () => {
        throw new Error("404");
      },
    });

    expect(state.style).toEqual(DEFAULT_CAPTION_STYLE);
    expect(state.styleSource).toBeNull();
    expect(state.originalStyle).toBeNull();
  });

  it("reports a transcript it could not read, and leaves the words alone", async () => {
    const state = await loadClipEditorState(clip(), {
      fetchTranscript: async () => {
        throw new Error("Failed to load transcript: 500");
      },
      fetchClipTranscript: async () => ({ words: [] }),
      fetchCaptionStyle: async () => ({ style: DEFAULT_CAPTION_STYLE, source: "job" }),
    });

    expect(state.words).toBeNull();
    expect(state.wordsError).toBe("Failed to load transcript: 500");
    // The style still arrived: one document failing does not take the others.
    expect(state.style).toEqual(DEFAULT_CAPTION_STYLE);
  });

  it("reads the job transcript once across two clips of the same job", async () => {
    let asks = 0;
    const fetchers = {
      fetchTranscript: async () => {
        asks += 1;
        return transcript;
      },
      fetchClipTranscript: async () => ({ words: [] }),
      fetchCaptionStyle: async () => ({ style: DEFAULT_CAPTION_STYLE, source: "job" }),
    };

    await loadClipEditorState(clip({ id: "c1" }), fetchers);
    await loadClipEditorState(clip({ id: "c2" }), fetchers);

    expect(asks).toBe(1);
  });
});

// The memo above is only sound while every caller that changes a job's
// transcript forgets it here. There is one such caller today; this walk is what
// stops a second one arriving without the line, because the symptom is an
// editor captioning with words the user has already corrected - no error, no
// failed request, just stale text.
describe("the transcript memo's invalidation", () => {
  const srcDir = fileURLToPath(new URL(".", import.meta.url));

  function sourceFiles(dir) {
    return readdirSync(dir).flatMap((name) => {
      const path = join(dir, name);
      if (statSync(path).isDirectory()) return sourceFiles(path);
      if (!/\.jsx?$/.test(name) || name.includes(".test.")) return [];
      return [path];
    });
  }

  const files = sourceFiles(srcDir);

  it("finds the source to walk", () => {
    expect(files.length).toBeGreaterThan(20);
  });

  it("is called by every component that changes a job's transcript", () => {
    const callers = files.filter((path) => {
      const src = readFileSync(path, "utf8");
      // api.js declares it; a caller invokes it.
      return /\bupdateTranscript\s*\(/.test(src) && !/export async function updateTranscript/.test(src);
    });

    expect(callers.length).toBeGreaterThan(0);
    for (const path of callers) {
      expect(readFileSync(path, "utf8")).toMatch(/\bforgetJobWords\s*\(/);
    }
  });
});

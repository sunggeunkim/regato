import { describe, it, expect } from "vitest";
import { resolveClipViews } from "./clipPreview";

/**
 * What a clip card plays, and when its poster stands in for that video.
 *
 * The poster is the reason these rules are worth pinning: a card that drops it
 * falls back to `preload="metadata"`, and a browser answers that by pulling
 * about 6 MB of the clip - measured at 122 MB over a twenty-card page.
 */

const clip = {
  id: "clip-1",
  index: 0,
  job_id: "job-1",
  preview_url: "/api/clips/job-1/clip_001_preview.mp4",
  poster_url: "/api/clips/job-1/clip_001_poster.jpg",
  clean_url: "/api/clips/job-1/clip_001_cropped.mp4",
};

const original = {
  name: "Original",
  // The migration names the clip's own files on both sides of this entry.
  clean_filename: "clip_001_cropped.mp4",
  captioned_filename: "clip_001_captioned.mp4",
};

const saved = {
  name: "Bigger text",
  clean_filename: "clip_001_Bigger_text_clean.mp4",
  captioned_filename: "clip_001_Bigger_text.mp4",
};

describe("resolveClipViews", () => {
  it("opens on the clip's own clean render, with the poster standing in for it", () => {
    const views = resolveClipViews({ clip, jobId: "job-1" });
    expect(views.previewUrl).toBe("/api/clips/job-1/clip_001_cropped.mp4");
    expect(views.posterUrl).toBe("/api/clips/job-1/clip_001_poster.jpg");
  });

  it("keeps the poster when the active version is the clip as it stands", () => {
    // Every clip with a captioned render gets an `Original` entry the moment
    // anybody lists its versions, and the batch listing does that for the whole
    // page a moment after it mounts. Its clean side IS the file the poster is a
    // still of, so a card that dropped the poster here dropped it everywhere.
    const views = resolveClipViews({
      clip,
      jobId: "job-1",
      versions: [original],
      activeVersion: "Original",
    });
    expect(views.previewUrl).toBe("/api/clips/job-1/clip_001_cropped.mp4");
    expect(views.posterUrl).toBe("/api/clips/job-1/clip_001_poster.jpg");
  });

  it("drops the poster for a saved version's own clean render", () => {
    const views = resolveClipViews({
      clip,
      jobId: "job-1",
      versions: [original, saved],
      activeVersion: "Bigger text",
    });
    expect(views.previewUrl).toBe("/api/clips/job-1/clip_001_Bigger_text_clean.mp4");
    expect(views.posterUrl).toBeUndefined();
  });

  it("drops the poster for the captioned view, which the still does not show", () => {
    const views = resolveClipViews({ clip, jobId: "job-1", showCaptions: true });
    expect(views.previewUrl).toBe("/api/clips/job-1/clip_001_preview.mp4");
    expect(views.posterUrl).toBeUndefined();
  });

  it("takes the clip's own clean render from the payload rather than its index", () => {
    // A split clip's files do not carry the clip's index, so the old
    // `clip_{index+1}_cropped.mp4` guess named a video belonging to something
    // else - or to nothing.
    const split = { ...clip, index: 4, clean_url: "/api/clips/job-1/clip_002_a_cropped.mp4" };
    const views = resolveClipViews({ clip: split, jobId: "job-1" });
    expect(views.previewUrl).toBe("/api/clips/job-1/clip_002_a_cropped.mp4");
    expect(views.posterUrl).toBe("/api/clips/job-1/clip_001_poster.jpg");
  });

  it("falls back to the naming convention for a clip served without one", () => {
    const { clean_url: _dropped, ...older } = clip;
    const views = resolveClipViews({ clip: older, jobId: "job-1" });
    expect(views.previewUrl).toBe("/api/clips/job-1/clip_001_cropped.mp4");
    expect(views.posterUrl).toBe("/api/clips/job-1/clip_001_poster.jpg");
  });

  it("offers no captioned view for a version that has no captioned render", () => {
    const cleanOnly = { name: "No captions", clean_filename: "clip_001_No_captions_clean.mp4" };
    const views = resolveClipViews({
      clip,
      jobId: "job-1",
      versions: [cleanOnly],
      activeVersion: "No captions",
      showCaptions: true,
    });
    expect(views.captionedVideoUrl).toBeNull();
    expect(views.captionsShown).toBe(false);
    expect(views.previewUrl).toBe("/api/clips/job-1/clip_001_No_captions_clean.mp4");
  });

  it("plays the clip's captioned body when it was rendered before previews had a file", () => {
    const { preview_url: _none, ...older } = clip;
    const views = resolveClipViews({ clip: older, jobId: "job-1", showCaptions: true });
    expect(views.previewUrl).toBe("/api/clips/job-1/clip_001_captioned.mp4");
  });
});

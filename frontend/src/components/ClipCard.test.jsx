import { describe, it, expect } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import ClipCard from "./ClipCard";
import { ClipVersionsProvider } from "../contexts/ClipVersionsContext";

/**
 * A clip card takes its saved versions from the page's shared fetch when there
 * is one above it, and fetches its own when there is not.
 *
 * `renderToStaticMarkup` does not run effects, so these pin the render rather
 * than the fetching - which is exactly the half that breaks when a component
 * moves onto a context: a hook read against a missing provider throws, and it
 * throws at mount, where no other test in the suite would see it.
 */

const clip = {
  id: "clip-1",
  index: 0,
  title: "A clip",
  description: "Its description",
  start_time: 0,
  end_time: 10,
  duration: 10,
  virality_score: 7,
  reasoning: "",
  preview_url: "/api/clips/job-1/clip_001_preview.mp4",
  segments: [],
  exports: [],
};

describe("ClipCard", () => {
  it("renders inside a page's shared version fetch", () => {
    const html = renderToStaticMarkup(
      <ClipVersionsProvider clipIds={[clip.id]}>
        <ClipCard clip={clip} jobId="job-1" />
      </ClipVersionsProvider>
    );
    expect(html).toContain("A clip");
  });

  it("renders on its own, with no provider above it", () => {
    const html = renderToStaticMarkup(<ClipCard clip={clip} jobId="job-1" />);
    expect(html).toContain("A clip");
  });

  it("shows no version dropdown until versions are known", () => {
    const html = renderToStaticMarkup(
      <ClipVersionsProvider clipIds={[clip.id]}>
        <ClipCard clip={clip} jobId="job-1" />
      </ClipVersionsProvider>
    );
    expect(html).not.toContain("Version History");
  });
});

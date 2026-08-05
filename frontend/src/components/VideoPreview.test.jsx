import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import VideoPreview from "./VideoPreview";

/**
 * The one property worth pinning here is what the browser is asked to fetch
 * before anybody presses play. `preload="metadata"` is not the cheap thing its
 * name suggests: measured in headless Chrome over twenty cards, each pulled
 * about 6 MB of its clip - 122 MB for a page - because the browser asks for the
 * whole file and reads until it has buffered enough. The twenty posters that
 * replace all of that come to 0.5 MB, and no video is asked for at all.
 */

const render = (props) => renderToStaticMarkup(<VideoPreview {...props} />);

describe("VideoPreview", () => {
  it("asks for no video at all when it has a poster to show", () => {
    const markup = render({
      src: "/api/clips/job-1/clip_001_cropped.mp4",
      poster: "/api/clips/job-1/clip_001_poster.jpg",
    });

    expect(markup).toContain('preload="none"');
    expect(markup).toContain('poster="/api/clips/job-1/clip_001_poster.jpg"');
  });

  it("falls back to loading metadata when there is no poster", () => {
    // A clip rendered before posters existed has nothing else to show, so it
    // keeps paying for its own first frame rather than showing a blank box.
    const markup = render({ src: "/api/clips/job-1/clip_001_cropped.mp4" });

    expect(markup).toContain('preload="metadata"');
    expect(markup).not.toContain("poster=");
  });

  it("treats an empty poster as no poster", () => {
    const markup = render({ src: "/a.mp4", poster: "" });

    expect(markup).toContain('preload="metadata"');
    expect(markup).not.toContain("poster=");
  });

  it("still plays the video it was given", () => {
    const markup = render({ src: "/a.mp4", poster: "/a.jpg" });

    expect(markup).toContain('src="/a.mp4"');
    expect(markup).toContain("controls");
  });
});

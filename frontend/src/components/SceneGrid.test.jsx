import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import SceneGrid from "./SceneGrid";

/**
 * SceneGrid is rendered to markup rather than driven in a DOM: it holds no state
 * and does no fetching, so its whole contract is the HTML it produces. That
 * keeps the one property worth pinning - every thumbnail being deferred until it
 * is near the viewport - testable without a browser, a jsdom or a fetch stub.
 */

function scenesWithThumbnails(count) {
  return Array.from({ length: count }, (_, i) => ({
    start_time: i * 10,
    end_time: i * 10 + 8,
    thumbnail_url: `/api/jobs/job-1/scenes/${i}/thumbnail`,
  }));
}

function render(scenes, selected = new Set()) {
  return renderToStaticMarkup(
    <SceneGrid scenes={scenes} selectedIndices={selected} onToggle={() => {}} />,
  );
}

function imgTags(markup) {
  return markup.match(/<img[^>]*>/g) ?? [];
}

describe("SceneGrid", () => {
  it("defers every thumbnail until it is near the viewport", () => {
    // A detected hour of video runs to hundreds of scenes and about a dozen
    // cells are on screen. Without this the picker fires one authenticated
    // request per scene the moment it opens.
    const tags = imgTags(render(scenesWithThumbnails(400)));

    expect(tags).toHaveLength(400);
    for (const tag of tags) {
      expect(tag).toContain('loading="lazy"');
    }
  });

  it("decodes thumbnails off the main thread", () => {
    const tags = imgTags(render(scenesWithThumbnails(3)));

    for (const tag of tags) {
      expect(tag).toContain('decoding="async"');
    }
  });

  it("gives every thumbnail a size to lay out around", () => {
    // A lazy image with no intrinsic size has nothing to reserve space for, so
    // the page would settle and then jump as each picture arrives.
    const tags = imgTags(render(scenesWithThumbnails(3)));

    for (const tag of tags) {
      expect(tag).toMatch(/width="\d+"/);
      expect(tag).toMatch(/height="\d+"/);
    }
  });

  it("renders a cell per scene, pointing at that scene's thumbnail", () => {
    const markup = render(scenesWithThumbnails(3));

    expect(markup).toContain('src="/api/jobs/job-1/scenes/0/thumbnail"');
    expect(markup).toContain('src="/api/jobs/job-1/scenes/2/thumbnail"');
    expect(markup).toContain("Scene 1");
    expect(markup).toContain("Scene 3");
  });

  it("shows a placeholder rather than an image for a scene with no thumbnail", () => {
    const scenes = scenesWithThumbnails(2);
    scenes[1].thumbnail_url = null;

    const markup = render(scenes);

    expect(imgTags(markup)).toHaveLength(1);
    expect(markup).toContain("No thumbnail");
  });

  it("marks the selected cells and leaves the rest alone", () => {
    const markup = render(scenesWithThumbnails(3), new Set([1]));

    expect(markup.match(/border-teal-500 bg-teal-50/g)).toHaveLength(1);
  });

  it("labels each cell with its span and length in the source", () => {
    const markup = render([
      { start_time: 65, end_time: 90.4, thumbnail_url: null },
    ]);

    expect(markup).toContain("1:05");
    expect(markup).toContain("1:30");
    expect(markup).toContain("(25s)");
  });
});

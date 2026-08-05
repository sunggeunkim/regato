/**
 * Which video a clip card plays, and whether the clip's poster still stands in
 * for it.
 *
 * Kept out of the card component so it can be tested on its own, the same
 * reason `clipSegments.js` holds the multi-range arithmetic: the rules here are
 * about which of several files is the right one, and getting that wrong is
 * invisible in the markup - the card still renders, it just plays or draws the
 * wrong thing, or loads a whole video it did not need to.
 *
 * Three files can be behind one card:
 *
 * - the clip's own clean render - its whole video, cropped, no captions and no
 *   decoration. This is the view a card opens on, and it is the file the
 *   poster is a still of.
 * - the clip's captioned view - what `preview_url` names: captions burned in
 *   plus whatever music and intro/outro the job asked for.
 * - a saved version's own renders, when one is selected.
 */

/** The name a clip's files carry, for a clip served by a build that did not
 * put its own clean render on the wire. Only right for a clip that still
 * carries its original index. */
export function conventionalClipName(clip) {
  return `clip_${String(clip.index + 1).padStart(3, "0")}`;
}

/** A version has captions only when it carries a captioned render of its own.
 * `video_filename` is the old field name for the same thing. */
export function versionCaptionedFilename(version) {
  return version.captioned_filename || version.video_filename || null;
}

/**
 * The URLs a card shows for one clip.
 *
 * `posterUrl` is the interesting one. The poster is a still of the clip's own
 * clean render, so it stands in for that one video and no other - and the test
 * is the file, not whether a version happens to be selected. The *Original*
 * version is the clip as it stands: its clean side is that very file, and
 * every clip with a captioned render gets an Original the moment anybody lists
 * its versions. Dropping the poster for any active version therefore dropped
 * it from essentially every card a moment after it mounted, which put
 * `preload="metadata"` back and with it the roughly 6 MB of video a browser
 * pulls per card to draw one picture.
 */
export function resolveClipViews({
  clip,
  jobId,
  versions = [],
  activeVersion = null,
  showCaptions = false,
}) {
  const clipName = conventionalClipName(clip);
  const ownCleanUrl = clip.clean_url || `/api/clips/${jobId}/${clipName}_cropped.mp4`;

  let cleanVideoUrl = ownCleanUrl;
  // Clips rendered before the preview got a file of its own have no
  // preview_url and no _preview.mp4, so they fall back to the captioned body
  // they have always played.
  let captionedVideoUrl =
    clip.preview_url || `/api/clips/${jobId}/${clipName}_captioned.mp4`;

  if (activeVersion) {
    const version = versions.find((v) => v.name === activeVersion);
    if (version) {
      if (version.clean_filename) {
        cleanVideoUrl = `/api/clips/${jobId}/${version.clean_filename}`;
      }
      // Never fall back to the original render here: it would play a different
      // clip while claiming to be the version the user selected.
      const captionedFilename = versionCaptionedFilename(version);
      captionedVideoUrl = captionedFilename
        ? `/api/clips/${jobId}/${captionedFilename}`
        : null;
    }
  }

  const captionsShown = showCaptions && captionedVideoUrl !== null;
  const previewUrl = captionsShown ? captionedVideoUrl : cleanVideoUrl;
  const posterUrl =
    previewUrl === ownCleanUrl ? clip.poster_url || undefined : undefined;

  return { ownCleanUrl, cleanVideoUrl, captionedVideoUrl, captionsShown, previewUrl, posterUrl };
}

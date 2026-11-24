// A clip link - `/jobs/:jobId/clips/:clipId` - names one clip of a job so it
// can be sent to someone and seen first when the link is opened.

// A clip link as a path inside the app, for navigating to it.
export function clipPath(jobId, clipId) {
  return `/jobs/${jobId}/clips/${clipId}`;
}

// The full address of a clip link, for copying into a message. `origin` is
// window.location.origin in the app.
export function clipUrl(origin, jobId, clipId) {
  return `${origin}${clipPath(jobId, clipId)}`;
}

// Which of a job's clips a link pins at the top of the job page, which stay
// in the clip list below it, and whether the link names a clip the job no
// longer has.
export function pinLinkedClip(clips, linkedClipId) {
  const pinned = clips.find((clip) => clip.id === linkedClipId) ?? null;
  if (!pinned) return { pinned: null, rest: clips, missing: Boolean(linkedClipId) };
  return { pinned, rest: clips.filter((clip) => clip !== pinned), missing: false };
}

// Which source a new job is made from: a YouTube URL or an uploaded file.
//
// The upload form offers both in one form with one submit button, and the rule
// holding that together is "last choice wins, exactly one source at a time".
// Kept out of the component because it is the part that must never drift into
// an ambiguous both-set state. Every function here is pure.

/** No source chosen yet: the empty URL and no file. */
export function emptySource() {
  return { url: "", file: null };
}

/**
 * Why this file cannot be the source, or null when it can be.
 *
 * Anything the browser calls video is accepted - ffmpeg reads the container
 * from the bytes, so mp4 gets no special treatment. So is a file the browser
 * could not identify at all, which is what it reports for containers it does
 * not know: refusing those would block a good video on the strength of a guess
 * the browser declined to make, and the server is the one that can really tell.
 */
export function fileRefusalReason(file) {
  if (!file) return null;
  if (!file.type || file.type.startsWith("video/")) return null;
  return `${file.name} is not a video file.`;
}

/**
 * Choose a file. The URL is cleared, not just ignored, so there is never a
 * both-set state for submit to resolve. A file that cannot be the source
 * leaves the source as it was - the caller shows `fileRefusalReason`, because
 * a drop that silently does nothing reads as the page being broken.
 */
export function withFile(source, file) {
  if (!file || fileRefusalReason(file)) return source;
  return { url: "", file };
}

/** Remove the chosen file, reopening the form to a URL. */
export function withoutFile(source) {
  return { ...source, file: null };
}

/**
 * Whether the URL input should refuse typing. Locked while a file is chosen:
 * disabling the input is what makes "exactly one source" true by construction
 * rather than something submit has to sort out.
 */
export function urlLocked(source) {
  return source.file !== null;
}

/**
 * The source a submit would use: "file", "url", or null for neither.
 * A whitespace-only URL is nothing to submit, so it counts as no source.
 */
export function activeSource(source) {
  if (source.file) return "file";
  if (source.url.trim()) return "url";
  return null;
}

/**
 * Whether the one submit button may fire, the same answer for both sources:
 * exactly one source is set, something is selected to export for, nothing is
 * already in flight, and manual mode has at least one playable time range.
 * Mirrors what the backend enforces, so the user is told at the form rather
 * than by a failed request.
 */
/**
 * What the chip for a chosen file says: the name plus a size a person can
 * read, so the user can confirm they picked the right file before submitting.
 * Decimal units (1 GB = 10⁹ bytes), matching what file managers report.
 */
export function fileChipLabel(file) {
  const gb = file.size / 1e9;
  const mb = file.size / 1e6;
  const size =
    gb >= 1
      ? `${gb.toFixed(1)} GB`
      : mb >= 1
        ? `${Math.round(mb)} MB`
        : `${Math.round(file.size / 1e3)} KB`;
  return `${file.name} (${size})`;
}

export function canSubmit({ source, mode, segments, platformCount, busy }) {
  if (busy || platformCount === 0 || !activeSource(source)) return false;
  if (mode !== "manual") return true;
  return segments.some(
    (s) => s.start !== "" && s.end !== "" && parseFloat(s.end) > parseFloat(s.start)
  );
}

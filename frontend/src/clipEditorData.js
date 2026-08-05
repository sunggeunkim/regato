/**
 * What the clip editor has to fetch before it can draw, and how often.
 *
 * Opening an editor needs three things from the server: the job's transcript
 * (the words the whole video says), the clip's own saved words (the edits
 * somebody made to them last time), and the clip's caption style. None of the
 * three depends on either of the others, so they are asked for together rather
 * than one after the next - the editor used to wait out three round trips in a
 * row to draw a first word.
 *
 * The job transcript is also the same document for every clip on the page. It
 * is about 700 KB for an hour of speech, and re-reading it per editor open
 * costs a request and ~5.5 ms of parsing to end up with the array already in
 * memory. `jobWords` remembers it per job for as long as the page lives.
 *
 * That memo is only sound because exactly one thing changes a job's transcript
 * - `PATCH /api/jobs/{id}/transcript`, which the transcript viewer sends - and
 * that caller forgets the job here afterwards. `clipEditorData.test.js` walks
 * the source for callers of `updateTranscript` and fails any that does not,
 * because the symptom of a missed invalidation is an editor quietly captioning
 * with words the user has already corrected.
 */
import { segmentsOf, spliceEditedWords } from "./clipSegments";

export const DEFAULT_CAPTION_STYLE = {
  font_family: "auto",
  font_size: "medium",
  font_color: "#FFFFFF",
  outline_style: "both",
  position: "bottom",
  animation: "karaoke",
  background_color: "#000000",
  background_opacity: 0.8,
};

/** jobId -> Promise of that job's flattened word list. */
const wordsByJob = new Map();

/**
 * The words a job's transcript holds, flattened out of its segments.
 *
 * Asked for the same job twice, this hands back the first ask's promise - so a
 * second editor open costs nothing, and two cards opening at once share one
 * request rather than racing for the same document. A failed ask is not
 * remembered, so the next open retries rather than inheriting the failure.
 */
export function jobWords(jobId, fetchTranscript) {
  const remembered = wordsByJob.get(jobId);
  if (remembered) return remembered;

  const pending = Promise.resolve()
    .then(() => fetchTranscript(jobId))
    .then((data) => data?.segments?.flatMap((seg) => seg.words || []) || [])
    .catch((err) => {
      if (wordsByJob.get(jobId) === pending) wordsByJob.delete(jobId);
      throw err;
    });
  wordsByJob.set(jobId, pending);
  return pending;
}

/** Forget a job's transcript, because it has just been changed. */
export function forgetJobWords(jobId) {
  wordsByJob.delete(jobId);
}

/** Forget every job's transcript. For tests; nothing in the app needs it. */
export function forgetAllJobWords() {
  wordsByJob.clear();
}

/**
 * Everything an editor session opens on, fetched concurrently.
 *
 * The clip's own saved words are spliced over the job's, and they are spliced
 * against the clip's *saved* segments - the boundaries those words were saved
 * against - rather than against anything the editor is holding unsaved.
 *
 * A clip nobody has word-edited has no saved transcript, and a clip with no
 * style of its own falls back to the default: both are ordinary answers here,
 * not failures. A job transcript that cannot be read is a failure, and it is
 * reported as `wordsError` with `words` left null so the caller can leave
 * whatever it was showing alone.
 */
export async function loadClipEditorState(
  clip,
  { fetchTranscript, fetchClipTranscript, fetchCaptionStyle },
) {
  const wordsAsk = jobWords(clip.job_id, fetchTranscript);
  const clipWordsAsk = Promise.resolve()
    .then(() => fetchClipTranscript(clip.id))
    .catch(() => null);
  const styleAsk = Promise.resolve()
    .then(() => fetchCaptionStyle(clip.id))
    .catch(() => null);

  const [settledWords, clipData, styleData] = await Promise.all([
    wordsAsk.then((words) => ({ words }), (err) => ({ err })),
    clipWordsAsk,
    styleAsk,
  ]);

  let words = null;
  let wordsError = null;
  if (settledWords.err) {
    wordsError = settledWords.err.message || "Failed to load transcript";
  } else {
    words = settledWords.words;
    if (clipData?.words?.length) {
      words = spliceEditedWords(words, clipData.words, segmentsOf(clip));
    }
  }

  return {
    words,
    wordsError,
    style: styleData?.style || DEFAULT_CAPTION_STYLE,
    styleSource: styleData?.source ?? null,
    originalStyle: styleData?.style || null,
  };
}

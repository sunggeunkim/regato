// Sending a video to the server in pieces.
//
// A whole video cannot cross the public site in one request: Cloudflare
// refuses a body over 100 MB at its own edge and answers the browser itself,
// so for anything real the bytes never arrive at all. The file is sliced here
// and sent a chunk at a time.
//
// Everything that touches the outside world is injected - the transport as
// `api`, the browser's memory as `store` - so this whole module is ordinary
// functions over ordinary values, and the tests need no browser.

/** Used only until the server says what it wants, which it does immediately. */
const FALLBACK_CHUNK_SIZE = 8 * 1024 * 1024;

/** The next piece to send, or null once the whole file has gone. */
export function nextChunk({ size, offset, chunkSize }) {
  if (offset >= size) return null;
  return { start: offset, end: Math.min(offset + chunkSize, size) };
}

/**
 * What decides that a re-picked file is the one we were already sending.
 *
 * A page that reloads cannot re-open a File on its own - browsers keep no
 * persistent handle - so the user picks it again and this recognises it from
 * what the browser will still say about it. The project is in the key because
 * the same recording uploaded to two projects is two transfers.
 */
export function resumeKey(file, projectId) {
  return `regato.upload:${projectId}:${file.name}:${file.size}:${file.lastModified}`;
}

function abortError() {
  return new DOMException("The upload was cancelled.", "AbortError");
}

/**
 * Send a file in chunks, resuming an earlier attempt at it when there is one.
 *
 * Resolves with the upload's id, which is what turns into a job. Rejects with
 * an AbortError if cancelled, leaving the transfer where it stopped so it can
 * be picked up again - cancelling is a pause, not a discard.
 *
 * The transfer stays remembered even once every byte has gone, because it is
 * not a job until a second request says so. `forgetUpload` is how the caller
 * closes it out, and `api.discard` is how the bytes are thrown away.
 */
export async function runChunkedUpload(
  file,
  { projectId, api, store, onProgress, signal, chunkSize = FALLBACK_CHUNK_SIZE } = {}
) {
  if (signal?.aborted) throw abortError();

  const key = resumeKey(file, projectId);
  let uploadId = null;
  let offset = 0;

  const remembered = store?.get(key);
  if (remembered?.uploadId) {
    try {
      const state = await api.probe(remembered.uploadId);
      // The server is the authority on how far it got; the browser only
      // remembered which transfer to ask about. The size has to agree, or a
      // stale entry would splice two different recordings together.
      if (state.size_bytes === file.size) {
        uploadId = remembered.uploadId;
        offset = state.received_bytes;
        chunkSize = state.chunk_size || chunkSize;
      }
    } catch (err) {
      // Only a 404 means the transfer is genuinely gone - swept, discarded, or
      // never there - and only then is starting again the right answer. A 500
      // or a dropped connection says nothing about whether the bytes are still
      // on the server, and treating it as "gone" would re-send an 800 MB
      // upload that was almost finished, leaving the old one to sit out its
      // full day on disk. Better to fail and let the user press the button
      // again, which is the one action that costs nothing.
      if (err?.status !== 404) throw err;
    }
    if (!uploadId) store?.remove(key);
  }

  if (!uploadId) {
    const started = await api.begin({
      project_id: projectId,
      filename: file.name,
      size_bytes: file.size,
    });
    uploadId = started.upload_id;
    offset = started.received_bytes ?? 0;
    chunkSize = started.chunk_size || chunkSize;
    store?.set(key, { uploadId, size: file.size });
  }

  // Never let the bar move backwards: a chunk that is retried restarts its own
  // fraction, and a bar that jumps back reads as something having gone wrong.
  let furthest = 0;
  const report = (bytes) => {
    if (!onProgress || !file.size) return;
    furthest = Math.max(furthest, Math.min(bytes / file.size, 1));
    onProgress(furthest);
  };
  report(offset);

  while (offset < file.size) {
    if (signal?.aborted) throw abortError();

    const piece = nextChunk({ size: file.size, offset, chunkSize });
    const length = piece.end - piece.start;
    const sending = offset;

    try {
      const state = await api.send(uploadId, offset, file.slice(piece.start, piece.end), {
        onProgress: (fraction) => report(sending + fraction * length),
        signal,
      });
      // An answer that leaves the offset where it was is not progress, and
      // sending the same chunk again would get the same answer forever. The
      // 409 path below guards against this; so must the accepted path, because
      // a 200 saying nothing moved is just as much of a standstill.
      if (state.received_bytes <= offset) {
        throw new Error("The upload stopped making progress on the server.");
      }
      offset = state.received_bytes;
    } catch (err) {
      const saidOffset = err?.status === 409 ? err.body?.received_bytes : undefined;
      if (typeof saidOffset !== "number") throw err;
      // The server disagrees about where we are, and says where it is. That is
      // the whole recovery story: a chunk whose answer went missing has
      // already landed, and one that never arrived has not, and both are
      // answered by carrying on from the number it gave.
      if (saidOffset === offset) {
        // It disagreed but named the offset we just used, so trying again
        // would ask the identical question forever.
        throw err;
      }
      offset = saidOffset;
    }
    report(offset);
  }

  // Deliberately *not* forgotten here. Every byte has gone, but the upload is
  // not a job yet - that is a second request, and it can fail. Forgetting now
  // would mean a file already sitting whole on the server gets sent again from
  // nothing, which is the one case resuming exists for. The caller forgets it
  // once a job exists.
  return { uploadId };
}

/**
 * Forget a transfer, once it has become a job or been given up on.
 *
 * Separate from the upload itself because finishing the bytes and finishing
 * the job are different moments, and only the caller knows the second one.
 */
export function forgetUpload(file, projectId, store) {
  store?.remove(resumeKey(file, projectId));
}

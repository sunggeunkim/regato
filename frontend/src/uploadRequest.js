// Sending a form whose body is worth watching go up the wire.
//
// fetch cannot report upload progress, and a video upload is minutes of it -
// indistinguishable from a hang without a number moving. XMLHttpRequest is the
// one standard browser API that reports it, so the upload request lives here,
// wrapped back into the promise shape every other api.js call has.

/**
 * The Error for an answer that refused, carrying the server's own reason.
 *
 * FastAPI puts it in `detail` - "File exceeds 2048 MB limit" - and that is the
 * message worth showing. A body that is not JSON (a proxy's error page) falls
 * back to the status code. Shared with the URL path in api.js, so both ways of
 * creating a job fail the same way.
 */
export function refusalError(status, responseText) {
  let message = `Request failed (${status})`;
  try {
    message = JSON.parse(responseText)?.detail || message;
  } catch {
    // keep the status-code message
  }
  return new Error(message);
}

/**
 * POST a FormData to a URL, resolving with the parsed JSON answer.
 *
 * `onProgress` is called with the fraction of the body sent, 0..1. Progress
 * without a known total is not reported: no number beats a wrong one.
 *
 * `signal` cancels the way fetch's does: the request is aborted mid-transfer
 * and the promise rejects with an AbortError, which callers treat as "the
 * user changed their mind" rather than a failure worth showing.
 */
export function postFormWithProgress(url, form, { onProgress, signal } = {}) {
  return new Promise((resolve, reject) => {
    const cancelled = () =>
      reject(new DOMException("The upload was cancelled.", "AbortError"));
    if (signal?.aborted) return cancelled();

    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) onProgress(event.loaded / event.total);
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        // Guarded: onload runs on the event loop, outside this executor's call
        // stack, so a throw here would settle the promise neither way and
        // leave the form waiting on an answer that never comes.
        try {
          return resolve(JSON.parse(xhr.responseText));
        } catch {
          return reject(new Error("The upload finished but the server's answer could not be read."));
        }
      }
      reject(refusalError(xhr.status, xhr.responseText));
    };
    xhr.onerror = () => reject(new Error("Upload failed: connection lost"));
    xhr.onabort = cancelled;
    signal?.addEventListener("abort", () => xhr.abort(), { once: true });
    xhr.send(form);
  });
}

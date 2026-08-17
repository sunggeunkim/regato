// Sending a form whose body is worth watching go up the wire.
//
// fetch cannot report upload progress, and a video upload is minutes of it -
// indistinguishable from a hang without a number moving. XMLHttpRequest is the
// one standard browser API that reports it, so the upload request lives here,
// wrapped back into the promise shape every other api.js call has.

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
        return resolve(JSON.parse(xhr.responseText));
      }
      // FastAPI puts the reason in `detail` - "File exceeds 2048 MB limit" -
      // and that is the message worth showing. A body that is not JSON (a
      // proxy's error page) falls back to the status code.
      let message = `Upload failed (${xhr.status})`;
      try {
        message = JSON.parse(xhr.responseText).detail || message;
      } catch {
        // keep the status-code message
      }
      reject(new Error(message));
    };
    xhr.onerror = () => reject(new Error("Upload failed: connection lost"));
    xhr.onabort = cancelled;
    signal?.addEventListener("abort", () => xhr.abort(), { once: true });
    xhr.send(form);
  });
}

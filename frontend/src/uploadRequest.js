// Sending a chunk of a video, and watching it go up the wire.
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
  let body = null;
  try {
    body = JSON.parse(responseText);
    message = body?.detail || message;
  } catch {
    // keep the status-code message
  }
  const error = new Error(message);
  // The status and the parsed body ride along, because some refusals are
  // instructions rather than failures: a chunk answered 409 carries the offset
  // the upload actually reached, and the caller carries on from there.
  error.status = status;
  error.body = body;
  return error;
}

/**
 * PUT one chunk of a video, resolving with the parsed JSON answer.
 *
 * A whole video cannot be sent in one request over the public site, so it
 * travels in pieces and this sends one of them. The offset belongs in the URL
 * rather than a header: it shows up in a proxy's access log, which is where
 * anybody debugging a stuck upload will look first.
 */
export function putBlobWithProgress(url, blob, options = {}) {
  return sendWithProgress("PUT", url, blob, options);
}

function sendWithProgress(method, url, body, { onProgress, signal } = {}) {
  return new Promise((resolve, reject) => {
    const cancelled = () =>
      reject(new DOMException("The upload was cancelled.", "AbortError"));
    if (signal?.aborted) return cancelled();

    const xhr = new XMLHttpRequest();
    xhr.open(method, url);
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
    xhr.send(body);
  });
}

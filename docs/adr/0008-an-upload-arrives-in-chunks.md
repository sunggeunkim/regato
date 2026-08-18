# ADR 0008 - an upload arrives in chunks

## Status

Accepted. Amends ADR 0005 on *where* an upload's digest is computed; the key it decides is unchanged.

## Context

A source video could not be uploaded over the public site at all.

`regamoment.com` is served through a Cloudflare Tunnel, and Cloudflare's free plan caps a request body at 100 MB.
It enforces that at its own edge: it reads `Content-Length`, answers the browser with its own 413 page, and hangs up.
The bytes never cross the router, never reach the tunnel, and never touch nginx or FastAPI - so nothing in any log we can read records that the upload was attempted.
The failure is invisible from inside the system, which is why it survived a whole feature about making uploads work.

Measured against production, with a stub upstream to make the boundary unambiguous:

| Request | Result |
|---|---|
| 5 MB to `regamoment.com/api/jobs` | 401 from FastAPI, whole body delivered |
| 110 MB to `regamoment.com/api/jobs` | 413 from Cloudflare, cut off after 2 MB |
| 110 MB straight to the origin nginx | 401 from FastAPI, all 115,343,557 bytes delivered |

The videos this product exists for are sermon recordings of 263 MB and 849 MB.

Raising the ceiling is not available.
Cloudflare Business is 200 MB, still under one real file, at $200 a month.
Pointing DNS at the origin instead would need an open inbound port and a TLS certificate on the LAN, both of which the network design deliberately avoids: nothing is port-forwarded and no certificate is managed anywhere behind the tunnel.

## Decision

**A video is sent in pieces, and every upload is sent that way.**

There is no size below which a video travels as one request.
One path means no behaviour that changes at a boundary, and no second path that is exercised only by small files and only in tests.
The single-request `file` parameter on `POST /api/jobs` is gone, and with it the two faults it carried: it wrote the whole file to disk on the event loop, freezing every request and every progress stream for the length of the write, and a refusal partway through left an orphan job directory with no row pointing at it.

**A transfer in progress is an `upload session`.**
It is begun by declaring how large the video will be, so one that could never be accepted is refused before a byte moves rather than an hour later.
Chunks are appended in order at a stated offset.
When the whole file is there it is *claimed* into a job.

**The staged file's own size is how much has arrived.**
No column mirrors it.
That fact then has exactly one copy and cannot drift from the bytes, and a process killed mid-chunk leaves a file whose size is honestly whatever landed - which is precisely what a resuming client needs to be told.
It also means an 849 MB video arrives with two database writes rather than one per chunk.

**Claiming deletes the session row.**
"Already used" and "never existed" become one answer, which is also the right answer to give a client that has lost track, and it makes claiming twice impossible without a status column to get out of step.

**An upload's digest is taken once, when its chunks are assembled.**
This is the amendment to ADR 0005.
That ADR decides an uploaded file is keyed `sha256:{hex}` of its bytes, and that decision is untouched: the same recording split any two ways produces one key, and a retry still inherits rather than recomputes.
What changes is one sentence of its rationale - that the digest is computed inside the streaming loop.
It cannot be, any more: a `SourceDigest` holds a live hashlib object that neither pickles nor copies, so a half-finished digest cannot cross an HTTP request.
The fear ADR 0005 names is re-reading gigabytes *on every run and every retry*; this is one read, once, at the moment the upload becomes a job.

The alternative considered was keeping the digest in process memory keyed by upload id.
Rejected: it is lost on any restart and on any second worker, so a whole-file fallback would have to exist anyway - and the fallback would then be the path almost never exercised.

**The finished file is renamed into the job's directory, not copied.**
`DATA_DIR/uploads` and `DATA_DIR/jobs` are siblings on one filesystem - in production, one docker volume - so the move is atomic and costs nothing.
A deployment that split them across mounts is not supported; the code falls back to a copy and says so in the log rather than failing silently.

**The job's directory is created only once its source is in hand**, so a refused job creation leaves nothing behind - and leaves the upload intact and resumable, so a mistake in the form is fixed by correcting the form rather than by sending a gigabyte again.

**Resuming survives a page reload, and needs the file picked again.**
The browser remembers only the upload's id; the server is the authority on the offset, and is asked.
A browser cannot re-open a `File` after a reload - there is no persistent handle short of the Chromium-only File System Access API - so the page cannot silently continue.
It asks for the same file again and recognises it by name, size and modification time.
That is still the difference between re-picking a file and re-sending 849 MB.

**Cancelling is a pause.**
The bytes already sent stay on the server and the transfer carries on where it stopped.
Removing the chosen file is what discards them.

**A chunk is 8 MiB, and the server says so.**
An order of magnitude under Cloudflare's ceiling and under the one nginx applies to the API, so a chunk is never near either.
An 849 MB video becomes about a hundred requests rather than thousands, and a chunk lost to a dropped connection costs seconds to send again.
The client is told the number rather than knowing it, so changing it needs no new frontend build; offsets are byte positions rather than chunk indices, so a transfer begun under one value resumes cleanly under another.

**A transfer nobody finishes is swept after 24 hours**, at startup, beside `fail_stranded_jobs` and on the same reasoning: what is left over from before this process started is nobody's work in progress.
Unlike a stranded job there is no user waiting on it and nothing to report, so it is removed rather than marked.
The sweep also collects staged files with no session at all, which is what a crash between writing the file and committing the row leaves behind, and which nothing else would ever clean up.

## Consequences

- `POST /api/jobs` takes `youtube_url` or `upload_id`, and no longer takes a file.
- `/api/uploads` gets its own nested nginx location with a real, non-zero ceiling of 16 MB, because under this design no single request carries a whole video.
  It needs its own `proxy_pass`: a nested location inherits headers and timeouts but never the content handler, and a block without one falls through to the static root and answers 404 to everything.
  That is not hypothetical - it happened, and only a request through real nginx showed it, because the config parsed and the whole suite stayed green.
- `/api/jobs` still has its ceiling lifted, which is now unnecessary. Tightening it is deliberately left for a later change, so that no browser holding a cached bundle is caught mid-upload against a proxy that just tightened.
- Chunks are written with `os.pwrite` in a thread, position-addressed, so two writers that somehow raced one offset write the same bytes over each other rather than doubling the file.
- The per-upload lock is process-local, which holds because this app runs a single worker. Adding workers means re-reading that; the offset precondition and `pwrite` are what keep the file correct regardless.
- A misplaced chunk is answered `409` carrying the offset the upload actually reached, so a client that lost an answer discovers the chunk already landed and carries on. That single rule is the whole idempotency story.
- There is no server-side view of transfers in flight, since nothing records progress but the file. Cheap to add later; adding it now would create a second copy of a fact.

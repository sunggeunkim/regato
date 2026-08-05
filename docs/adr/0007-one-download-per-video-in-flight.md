# ADR 0007 - a video is downloaded once for the jobs that ask together

## Status

Accepted

## Context

Fetching the source is the first thing a run does and, for a long video, one of the two things it spends real time on.
An hour of 1080p is several hundred megabytes pulled across the internet from a host that rate-limits us.

A job's source video is stored under its own job id (`jobs/{job_id}/source.mp4`), so no job can see any other's.
That is exactly right for a retry: the same job comes back, finds its own file, and skips the fetch.
It is useless for the two endpoints that ask for one video from several jobs in one breath.
`POST /api/jobs/ab-test` mints a job per prompt version and `POST /api/jobs/batch` takes a list of links that may repeat one, and both launch every job in the same instant.
All of them look for their own stored copy, all of them miss, and all of them fetch the same bytes over one link at the same time.

This is the same shape ADR 0006 settled for transcripts, a stage later: several jobs about one video, started together, each doing the expensive thing.
There the answer had two halves - a stored transcript for jobs separated in time, and an in-flight *production* for jobs started together.

## Decision

**At most one run at a time downloads a given video; anything else about that video waits for it and takes a copy.**

The key is the source key alone - the video, and nothing about the model, the job or the audience.

**A waiter copies the file rather than pointing at it.**
Every stage after the download reads the job's own `source.mp4`, and a job pointed at another job's file would lose its source the moment that job was deleted.
A local copy is 0.24 s for 700 MB, against minutes for the fetch it replaces.
A copy that cannot be made - the other job was deleted between the hand-off and here, the disk filled - is a miss and nothing more: that run downloads for itself.

**The hand-off happens as soon as the file is whole**, before the fetching run stores its own copy in the object store, so waiters start their copies rather than waiting out an upload that has nothing to do with them.

**Sharing the bytes is safe by what can reach the stage.**
Only a job whose source is a URL downloads anything, and the only URLs this app mints a key for are YouTube links - public content, where the whole point of a key is that the same link submitted twice is the same video.
An upload is keyed `sha256:` and is never downloaded, so the private case never arrives here.
A job with no key - a video we cannot name - neither joins a download nor lets one join its own, which is what every job did before this existed.

**There is deliberately no stored counterpart.**
Nothing files a shared copy of a video that a later job could take.
Reuse across time is worth having for a transcript, which is small, expensive and immutable; a source video is large, cheap to fetch again relative to its size on disk, and would raise questions about lifetime and eviction that nothing yet needs answered.
The in-flight half is where the whole of this particular waste is, because the jobs that ask for one video are minted together by construction.

**The waiting machinery is shared with transcription.**
`services/single_flight.py` holds it, and neither `transcript_cache` nor `source_download` owns a second copy.
Two subtleties make that worth insisting on: the claim is registered with no `await` between the look and the claim, so two runs cannot both come away believing they are the producer, and the wait is shielded, so a job cancelled while waiting does not cancel the run everybody else is waiting on.
Two homes for that reasoning is how the two of them end up disagreeing about it.

## Consequences

A three-leg A/B test fetches the video once instead of three times.
Measured with a 2.0 s stand-in for the download, charged against a link all three share the way a real one is: 3 downloads and 6.34 s against 1 and 2.27 s.
With a real hour-long video the saving is N-1 whole downloads, and the bandwidth of them.

A run that fails or is cancelled while downloading releases its waiters to fetch for themselves, so a lost leader costs one wasted wait rather than the whole batch.

The registry is in process, like the GPU lock, the event bus and the live-pipeline set.
A second process would fetch a second copy, which is wasteful rather than wrong - each job's source is its own file either way.

The download stage now has three steps where it had one, and a waiter reports a different message from a fetcher.
`backend/tests/test_concurrent_download.py` pins both, along with the copy, the failure path and the unnamed-video opt-out.

# Features

## Core Pipeline

- **YouTube Download** — Paste a URL; video is downloaded via yt-dlp. Metadata preview (title, duration, resolution, thumbnail) available before job creation.
- **File Upload** — Upload a video file directly (up to 2 GB configurable).
- **Transcription** — Local audio transcription via faster-whisper with word-level timestamps. Configurable model size (tiny/base/small/medium/large-v3), device (cpu/cuda), and compute type.
- **AI Segment Analysis** — OpenAI structured outputs identify the most engaging 15-60s segments. Configurable via custom system prompts with per-project prompt versioning.
- **Manual Segment Selection** — Define clip boundaries manually as an alternative to AI analysis. Each range becomes its own clip, unless ranges carry the same `group` key: those are stitched into one multi-segment clip, in the order they were arranged rather than in time order, and the group sits where its first range sat in the overall clip order. Ranges sharing a group may not overlap (rejected with a 400), since they play back to back; ranges in different groups may overlap freely. Grouping is currently reachable through the API only - the manual-selection UI cannot yet express a group.
- **Frame-Accurate Extraction** — ffmpeg extracts clips at exact timestamps.
- **Vertical Crop with Face Detection** — OpenCV Haar cascade detects faces (sampled every 30th frame), centers the 9:16 crop on the median face position, falls back to center crop.
- **Animated Captions** — ASS subtitles with word-level timing burned in via ffmpeg. Three animation styles: karaoke highlight (`\kf` tags), word-by-word pop (scale-in), or plain. Captions are fully customizable: font family (auto-detects CJK), size (small/medium/large), color (hex), outline style (none/outline/shadow/both), and vertical position (top/center/bottom). Can be disabled per job. Caption language is chosen per job (English or Korean, default Korean): the job transcript stays in the spoken language, and captions are translated when the two differ.
- **Background Music Mixing** — Upload audio tracks per project. ffmpeg `amix` filter loops and trims the music to match clip duration with configurable volume, fade-in, and fade-out.
- **Intro/Outro Overlays** — Upload image or video overlays per project. Images are converted to video segments; everything is stitched via ffmpeg concat.
- **Platform-Specific Export** — Optimized encoding presets per platform:
  - Instagram Reels: 1080x1920, 3.5 Mbps, AAC 128k
  - YouTube Shorts: 1080x1920, 8 Mbps, AAC 192k
  - TikTok: 1080x1920, 4 Mbps, AAC 128k
- **Universal Export** — Single export format compatible with all platforms. Uses the highest quality settings (8 Mbps, AAC 192k, 30 fps) so one file can be uploaded to Instagram, YouTube, and TikTok without re-encoding. Selectable in the upload form as a one-click alternative to per-platform exports.
- **Real-Time Progress** — Server-Sent Events stream pipeline progress to the browser via an in-process pub/sub event bus. Transcription runs one job at a time on the GPU, so a job that has to wait its turn reports "waiting for GPU" and only switches to "transcribing" once the GPU is actually its own - a queued job no longer looks identical to a running one.
- **Per-Stage Timings** — Every job records how long each pipeline stage took, saved as the stage ends so a job that failed or was cancelled still says how far it got. Returned from the job API as `stage_timings` and listed per stage on the job page once the job stops running. Time spent queued for the GPU is recorded separately as `waiting_for_gpu`, so a job that waited four minutes and transcribed for one is distinguishable from one that transcribed for five.

- **Retry & Restart Recovery** — Retry re-runs a job from the start. It refuses with a 409 while that job's pipeline is actually running, so two runs can never write the same job, transcript, clips and exports at once; the job page shows the reason, which says whether the run is still working or still stopping after a cancel. On startup, any job left in a live status is marked failed with "Interrupted by a server restart", since nothing can be running in a process that has just booted - so a job stranded by a restart is retryable instead of looking busy forever.

## Organization & Workflow

- **Projects** — CRUD with job counts and last-activity tracking. Scoped to tenants when a workspace is active. All jobs must belong to a project.
- **Tagging** — Create tags with custom name and color. Assign/unassign tags to jobs. Filter by tag in job listing and clip library.
- **Prompt Versioning** — Immutable, auto-incrementing prompt versions per project. Each stores: system prompt, optional user prompt, min/max clip duration. Creating a job with a custom prompt auto-creates a new version. Includes a default system prompt fallback.
- **Custom User Prompts** — Users can provide additional instructions (up to 2000 chars) when creating jobs to guide clip selection (e.g., "focus on funny moments", "avoid sponsorship segments"). User prompts are appended to the transcript sent to the LLM. Preserved on both the job record and prompt version for reproducibility.
- **Prompt Presets** — Reusable prompt templates with name, description, and user prompt text. Users can create personal presets; admins can create global presets visible to all users. Full CRUD with ownership isolation.
- **Job Templates** — Save reusable combinations of platforms, mode, caption style, audio config, overlay config, prompt version, and duration constraints. Full CRUD.
- **Clip Library** — Browse all generated clips across jobs. Search by title/description, filter by project, tag, platform, or date range. Sort by date, virality score, or duration. Paginated. Respects tenant scoping.
- **Batch Download** — Download all clips from a job as a ZIP, with optional platform and clip index filters.
- **Batch Job Creation** — Submit multiple YouTube URLs at once; each gets its own job and pipeline run.
- **A/B Prompt Testing** — Run the same video through multiple prompt versions simultaneously. Compare results side by side in the frontend.

## Clip Editing

- **Edit Metadata** — Update clip title and description inline.
- **Trim** — Re-render a clip from an edited list of source ranges, or from a single start/end pair. The clip is re-extracted, re-cropped and re-exported for its platforms; several ranges are stitched back into one clip in the order given, so a multi-segment story clip stays multi-segment.
- **Build a clip from several parts of the video** — The editor shows the whole video with the clip's pieces marked on it. Add a piece from wherever the playhead is, select one to trim it, reorder them, or drop one. The clip plays in the order the pieces are arranged, which need not be the order they appear in the video, and the total a viewer will watch is shown alongside the selected piece's own length. Preview steps from piece to piece, so the gaps are never heard. A clip of one piece looks and behaves exactly as it always has.
- **Split** - Cut a clip in two where the viewer is watching. The split point is a position on the rendered clip, from its start to its end, so there is no way to name a moment the clip does not contain and a clip arranged out of chronological order splits as readily as any other. The original clip becomes the first half and a new clip is created for the second; both are re-rendered and re-exported for their platforms. A multi-segment clip divides its ranges between the halves rather than collapsing each half to a single span: the ranges are walked in playback order and only the one the split point falls inside is cut in two. Each half has to keep at least a second of footage.
- **Re-Caption** — Re-burn captions with a different style on an existing clip, then re-export for all platforms.
- **AI Caption Suggestions** — Generate platform-specific social media captions with hashtags via OpenAI (Instagram, YouTube, TikTok each get tailored guidance).

## Transcript

- **View & Edit** — Read the full transcript; edit segments (start, end, text) and save back.
- **Translation** — Translate transcript to any language via OpenAI. Preserves original timing, saves as a separate `transcript_{language}.json` file.

## User Management & Multi-Tenancy

- **Google OAuth** — Login via Authlib with session-based auth stored in the database.
- **User Roles** — Three levels: `pending` (new signups), `approved` (can use the app), `admin` (can manage users). Admin auto-promotion via `ADMIN_EMAIL` env var.
- **Admin Panel** — List/filter users, approve/reject pending users, change roles, delete users, view system stats.
- **Tenants (Workspaces)** — Create tenants, invite members by email with roles (owner, admin, member, viewer). Switch active workspace context. Projects and jobs are scoped to tenants.
- **Job Sharing** — Share individual jobs with your tenant so other members can view them.

## Storage

- **Local Filesystem** — Default. All files stored under `DATA_DIR`.
- **Cloudflare R2 / S3** — Set `STORAGE_BACKEND=s3` to persist files to R2 or any S3-compatible storage. Pipeline uploads source videos, transcripts, final exports, and project assets after each stage. Routes serve files via presigned URL redirects with local-file fallback. R2 keys mirror local paths (no DB schema changes). All R2 helpers are no-ops when disabled.

## Additional Services

- **Text-to-Speech** — Generate speech audio via OpenAI TTS (`tts-1` model) with 6 voice options. Standalone generation endpoint (not integrated into the clip pipeline).
- **Watermark Service** — ffmpeg overlay filter with configurable position and opacity. Upload/manage watermark images per project. Service exists but is not yet wired into the pipeline.
- **Scene Detection** — ffprobe-based scene change detection with configurable threshold. Utility function exists but is not yet wired into the pipeline or any route.
- **Webhook Notifications** — Configure a per-project webhook URL (CRUD). HTTP POST notifier service exists but is not yet called from the pipeline.

---

## Not Yet Implemented

- **Social Media Posting** — Connect Instagram/YouTube/TikTok accounts and post clips directly. Routes exist as placeholders (returns "not_implemented").
- **Clip Performance Tracking** — Pull engagement metrics from social platforms. DB models exist but nothing populates them.
- **Email / Browser Push Notifications** — Only webhook is available (and not yet wired).
- **Re-Export for Additional Platforms** — Endpoint exists as a stub.
- **Scheduled Processing** — No time-based scheduling or priority queue. Batch jobs all fire simultaneously.
- **Montage / Compilation Mode** — Combine clips from multiple jobs into a single video.

# Feature Brainstorm

## Current State

The app takes long-form video (YouTube URL or file upload), transcribes with Whisper, identifies engaging segments via OpenAI or manual selection, then extracts/crops/captions/exports clips for Instagram Reels, YouTube Shorts, and TikTok. It has project organization, prompt versioning, tagging, real-time progress via SSE, and Google OAuth with admin approval.

---

## High Priority - Core UX Gaps

### 1. Caption Styling
Currently captions are hardcoded white text with a black outline. Users should be able to customize:
- Font family (from a curated list)
- Font size and color
- Outline/shadow style
- Position (top/center/bottom)
- Animation style (current karaoke highlight, word-by-word pop, none)

This is per-project or per-job. Store as a "caption preset" alongside prompt versions.

### 2. Clip Library / Search
There's no way to browse clips across jobs. Add a `/clips` page that shows all generated clips with:
- Search by title/description
- Filter by project, tag, platform, date range
- Sort by virality score, date, duration
- Grid view with video thumbnails

### 3. Batch Download
Currently users download one clip at a time. Add:
- "Download All" button on job detail (zips all exports)
- Per-platform "Download All Instagram" etc.
- Checkbox selection for downloading specific clips

### 4. Background Music / Audio Overlay
Add optional background music track to clips:
- Upload custom audio files per project
- Volume control (music vs. original audio ratio)
- Fade in/out at clip boundaries
- Small curated library of royalty-free tracks

### 5. Intro/Outro Overlays
Allow users to add branding to clips:
- Upload an image/short video as intro (1-3s)
- Same for outro with optional call-to-action
- Per-project setting so all clips get consistent branding

---

## Medium Priority - Workflow Improvements

### 6. Job Templates / Presets
Save a combination of settings as a reusable template:
- Platform selection
- Mode (AI/manual)
- Prompt version reference
- Caption style
- Duration constraints

One-click "Use template" when creating a new job.

### 7. Clip Editing
After clips are generated, allow light editing without re-running the full pipeline:
- Trim start/end by a few seconds
- Edit title and description inline
- Re-generate captions with different styling
- Re-export for additional platforms

### 8. Completion Notifications
Alert users when jobs finish (especially for long videos):
- Email notification with clip count and link
- Browser push notifications
- Optional webhook URL for automation

### 9. Transcript Viewer
Show the full transcript alongside the video with:
- Clickable timestamps that jump to that point
- Highlight which segments were selected as clips
- Manual segment selection by clicking/dragging on transcript text
- Fix typos.

### 10. Video Preview Before Submission
Before creating a job, show:
- Video duration and resolution (from yt-dlp metadata)
- Estimated processing time
- Thumbnail preview
- For manual mode: visual timeline with segment markers

---

## Lower Priority - Scale & Polish

### 11. Smart Face Tracking
Current cropper samples face position every 30th frame and averages. Improve to:
- Track the primary speaker throughout
- Handle multiple people (focus on who's talking)
- Smooth pan transitions instead of static crop

### 12. Scene Detection
Auto-detect visual scene changes and use them as clip boundary hints:
- Feed scene boundaries to the AI alongside transcript
- Avoid clips that cut mid-scene awkwardly
- Show scene markers on the transcript timeline

### 13. Multi-Language Caption Translation
After transcription, offer to:
- Translate captions to other languages
- Generate dual-language subtitles (original + translation)
- Use the detected language to auto-select appropriate fonts

### 14. Analytics Dashboard
Track and display:
- Processing time per pipeline stage (identify bottlenecks)
- Storage usage per project/user
- API cost estimates (OpenAI tokens, compute time)
- Job success/failure rates

### 15. Watermark / Branding Overlay
Add a semi-transparent logo or text to all clips:
- Upload logo image per project
- Position (corner selection)
- Opacity control
- Optional "created with" badge

### 16. Team Collaboration
Allow multiple users on a project:
- Invite by email
- Role-based access (viewer, editor, admin)
- Activity log of who created/edited what

### 17. Cloud Storage Integration ✅
Offload clip files to Cloudflare R2 (S3-compatible) storage:
- ~~S3 / Google Cloud Storage backend~~ Cloudflare R2 via boto3 with `S3_ENDPOINT_URL`
- Pipeline uploads persistent files (source, transcripts, exports, project assets) after each stage
- Presigned download URLs with time-based caching; routes redirect to presigned URLs
- Local disk used as processing cache; R2 helpers are no-ops when `STORAGE_BACKEND=local`

### 18. Scheduled / Queued Processing
For users with many videos:
- Queue multiple URLs at once (paste a list)
- Priority ordering
- Schedule processing for off-peak hours
- Batch upload via CSV (URL, title, segments)

---

## Exploratory / Future Ideas

### 19. A/B Prompt Testing
Run the same video through multiple prompt versions and compare results side by side. Track which prompts consistently produce higher virality scores.

### 20. Social Media Analytics Integration
Connect YouTube/Instagram/TikTok accounts to:
- Pull view counts and engagement metrics for posted clips
- Correlate virality scores with actual performance
- Learn which clip characteristics perform best

### 21. AI-Suggested Captions / Hashtags
After clip generation, use AI to:
- Generate platform-specific captions with hashtags
- Suggest posting times based on audience data
- Create A/B caption variants

### 22. Montage / Compilation Mode
Combine multiple clips into a single longer video:
- Select clips from different jobs
- Add transitions between clips
- Export as a compilation reel

### 23. Voice Cloning / TTS Narration
Add AI-generated voiceover:
- Summarize clip content as a hook intro
- Text-to-speech with voice cloning
- "What happens next" style narration overlays

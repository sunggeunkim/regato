# Research: Clip Cutting, Editing, and Merging

## Summary

This document covers implementation approaches for clip cutting/trimming (Task #2) and clip merging (Task #3). It includes UI recommendations, backend approaches using ffmpeg, and competitive analysis.

## Part 1: Clip Cutting and Editing

### Backend Approach

ffmpeg supports frame-accurate clip extraction. The existing `extractor.py` already does basic extraction. For user-driven trimming, the key is providing accurate preview and cut-point selection.

#### Trim/Cut Command

```bash
# Frame-accurate extraction (re-encodes for precision)
ffmpeg -y -i input.mp4 \
  -ss {start_time} -to {end_time} \
  -c:v libx264 -preset fast -crf 18 \
  -c:a aac -b:a 192k \
  -movflags +faststart \
  output.mp4
```

Note: Using `-ss` before `-i` (input seeking) is faster but may not be frame-accurate. Using `-ss` after `-i` (output seeking) is frame-accurate but slower. For user-facing trimming where precision matters, use output seeking (place `-ss` after `-i`).

#### Split Operation

For splitting a clip at a specific point, generate two outputs:

```bash
# First half
ffmpeg -y -i input.mp4 -to {split_point} -c copy first_half.mp4
# Second half
ffmpeg -y -i input.mp4 -ss {split_point} -c copy second_half.mp4
```

Using `-c copy` (no re-encode) is fast but may not be perfectly frame-accurate. For user-facing splits where precision matters, re-encode with `-c:v libx264`.

### API Design

```
POST /api/clips/{clip_id}/trim
Body: { "start_time": 2.5, "end_time": 15.3 }

POST /api/clips/{clip_id}/split
Body: { "split_at": 8.0 }

GET /api/clips/{clip_id}/preview?t={timestamp}
Returns: JPEG frame at the given timestamp (for scrubbing)

GET /api/clips/{clip_id}/thumbnail-strip?count=20
Returns: Array of thumbnail images at evenly-spaced intervals
```

### Frontend: Timeline UI

Based on research, the recommended approach for a web-based video timeline editor includes:

#### Core Components

1. **Video Player** -- HTML5 `<video>` element with controlled playback
2. **Timeline Bar** -- Horizontal track showing the clip duration with draggable handles
3. **Trim Handles** -- Left/right handles for adjusting start/end points
4. **Playhead** -- Vertical line showing current position, synced with video
5. **Thumbnail Strip** -- Row of frame thumbnails beneath the timeline for visual reference
6. **Time Display** -- Numeric start/end/duration display

#### Recommended Libraries

- **No heavy framework needed**: A simple custom timeline can be built with React + CSS. The video element API provides `currentTime`, `duration`, `seeking` events.
- **For advanced editing**: [React Video Editor](https://www.reactvideoeditor.com/) provides a modular timeline component with drag/snap/zoom, built on Remotion + Tailwind.
- **Remotion `<Timeline>`**: If the project later needs multi-track editing, Remotion provides a production-ready timeline component with zoom handling.

#### Implementation Approach (Simple)

For Regato's needs, a simple single-track trimmer is sufficient for the initial implementation:

```jsx
// Simplified component structure
function ClipEditor({ clipId }) {
  return (
    <div>
      <VideoPlayer src={clipUrl} onTimeUpdate={handleTimeUpdate} />
      <ThumbnailStrip clipId={clipId} count={20} />
      <TrimBar
        duration={duration}
        startTime={startTime}
        endTime={endTime}
        onStartChange={setStartTime}
        onEndChange={setEndTime}
      />
      <TimeDisplay start={startTime} end={endTime} />
      <button onClick={handleTrim}>Apply Trim</button>
    </div>
  );
}
```

Key interactions:
- Dragging trim handles updates the preview (seek video to handle position)
- Clicking "Apply Trim" sends the trim request to the backend
- The trimmed clip replaces or creates a new clip record

## Part 2: Clip Merging

### Backend Approach

ffmpeg provides three concat methods. Since Regato's clips are all processed through the same pipeline (same codec, resolution, frame rate), the **concat demuxer** is the recommended primary approach.

#### Method 1: Concat Demuxer (Same-format clips, lossless, fastest)

```python
import tempfile
import subprocess
from pathlib import Path

def merge_clips(clip_paths: list[Path], output_path: Path) -> Path:
    """Merge clips using ffmpeg concat demuxer (no re-encode)."""
    # Create concat list file
    with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False) as f:
        for path in clip_paths:
            f.write(f"file '{path}'\n")
        concat_file = f.name

    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0",
            "-i", concat_file,
            "-c", "copy",
            "-movflags", "+faststart",
            str(output_path),
        ],
        check=True,
        capture_output=True,
    )
    return output_path
```

#### Method 2: Concat Filter (Mixed formats, with re-encode)

For clips from different sources/jobs that may have different specs:

```python
def merge_clips_mixed(clip_paths: list[Path], output_path: Path) -> Path:
    """Merge clips with different formats using concat filter."""
    inputs = []
    filter_parts = []
    for i, path in enumerate(clip_paths):
        inputs.extend(["-i", str(path)])
        filter_parts.append(f"[{i}:v][{i}:a]")

    filter_complex = (
        "".join(filter_parts)
        + f"concat=n={len(clip_paths)}:v=1:a=1[outv][outa]"
    )

    subprocess.run(
        [
            "ffmpeg", "-y",
            *inputs,
            "-filter_complex", filter_complex,
            "-map", "[outv]", "-map", "[outa]",
            "-c:v", "libx264", "-crf", "18",
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            str(output_path),
        ],
        check=True,
        capture_output=True,
    )
    return output_path
```

#### Adding Transitions

For fade transitions between clips, the `xfade` filter in ffmpeg supports: fade, wipeleft, wiperight, slideup, slidedown, circlecrop, rectcrop, dissolve, and more.

### API Design

```
POST /api/clips/merge
Body: {
  "clip_ids": ["id1", "id2", "id3"],
  "transition": "none" | "fade" | "dissolve",
  "transition_duration": 0.5
}
Returns: { "clip_id": "new_merged_id" }
```

### Frontend: Merge UI

The merge UI should allow:
1. **Selection**: Checkbox or click-to-select clips from the clip library
2. **Ordering**: Drag-and-drop to reorder selected clips
3. **Preview**: Show ordered thumbnails with optional transition indicators
4. **Transition options**: Dropdown for transition type between each pair
5. **Merge button**: Triggers the merge and shows progress

### Best Practices

1. **Validate compatibility** before merging: Use ffprobe to check codec, resolution, and frame rate of all clips. If they match, use concat demuxer (fast, lossless). If not, use concat filter (slower, minor quality loss).
2. **Normalize audio levels**: Use the `loudnorm` filter to avoid jarring volume differences between clips.
3. **GOP-aligned cuts**: When extracting clips for later merging, use `-force_key_frames` to ensure clean concat without re-encoding.
4. **Handle edge cases**: Clips with no audio track, different pixel formats, or different sample rates.

## Competitive Analysis

### How Competitors Handle Editing

| Feature | OpusClip | Vizard | CapCut |
|---|---|---|---|
| Timeline editing | Basic trim only | Text-based editing + timeline | Full multi-track timeline |
| Clip merging | Not available | Limited (within same video) | Full merge with transitions |
| Mobile editing | Limited | Limited | Excellent |
| Undo/redo | No | Yes | Yes |

### Recommendation for Regato

Start simple and iterate:
1. **Phase 1**: Single-clip trim/cut with visual timeline (handles 80% of use cases)
2. **Phase 2**: Merge multiple clips with simple cut transitions
3. **Phase 3**: Add transition effects, multi-track timeline if needed

## Sources

- [How to Merge and Concatenate Videos with FFmpeg (2026)](https://wavespeed.ai/blog/posts/blog-how-to-merge-concatenate-videos-ffmpeg/)
- [FFmpeg Concat Made Easy: 3 Ways to Combine Videos](https://cloudinary.com/guides/video-effects/ffmpeg-concat)
- [How to Concatenate Videos Using FFmpeg (Mux)](https://www.mux.com/articles/stitch-multiple-videos-together-with-ffmpeg)
- [Remotion: Build a Timeline-Based Video Editor](https://www.remotion.dev/docs/building-a-timeline)
- [React Video Editor: Timeline Component](https://www.reactvideoeditor.com/features/timeline)
- [Designing a Timeline for Mobile Video Editing (img.ly)](https://img.ly/blog/designing-a-timeline-for-mobile-video-editing/)
- [Best Open Source Video Editor SDKs: 2025 Roundup](https://img.ly/blog/best-open-source-video-editor-sdks-2025-roundup/)

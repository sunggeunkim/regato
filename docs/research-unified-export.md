# Research: Unified Clip Export for All Platforms

## Summary

All three target platforms (Instagram Reels, TikTok, YouTube Shorts) share a common baseline of specifications. A single "universal" export can satisfy all three, with the key decision being which bitrate strategy to use.

## Platform Specifications Comparison

| Specification | Instagram Reels | TikTok | YouTube Shorts |
|---|---|---|---|
| **Resolution** | 1080x1920 | 1080x1920 | 1080x1920 |
| **Aspect Ratio** | 9:16 | 9:16 | 9:16 |
| **Video Codec** | H.264 | H.264 (H.265 also accepted) | H.264 (H.265 also supported) |
| **Audio Codec** | AAC-LC, Stereo, 48kHz | AAC, Stereo, 48kHz | AAC-LC or Opus |
| **Video Bitrate** | 3,500-4,500 kbps | 2,000-4,000 kbps (up to 10-12 Mbps for best quality) | ~8 Mbps (1080p30), ~12 Mbps (1080p60) |
| **Audio Bitrate** | 128 kbps+ | 128 kbps+ | 128 kbps+ |
| **Frame Rate** | 30 or 60 fps | 24-60 fps (30 recommended) | 30 or 60 fps |
| **Container** | MP4 or MOV | MP4 or MOV | MP4 (recommended) |
| **Max Duration** | Up to 15 min (uploaded) | Up to 60 min | 3 minutes |
| **Max File Size** | 4GB (650MB for Reels <10 min) | 500MB (web), 287.6MB (mobile) | 256GB (general YouTube limit) |

## Recommended Universal Export Preset

Based on the analysis, the following single preset satisfies all platforms:

```python
UNIVERSAL_PRESET = {
    "resolution": "1080x1920",
    "video_codec": "libx264",
    "profile": "high",
    "level": "4.2",
    "pixel_format": "yuv420p",
    "video_bitrate": "8000k",     # Meets YouTube's recommendation
    "maxrate": "8000k",
    "bufsize": "16000k",
    "fps": 30,
    "audio_codec": "aac",
    "audio_bitrate": "192k",      # High enough for all platforms
    "audio_sample_rate": "48000",
    "audio_channels": 2,
    "movflags": "+faststart",     # Required for streaming playback
    "max_duration": 60,           # YouTube Shorts limit (shortest common)
}
```

### Rationale

- **Bitrate at 8 Mbps**: YouTube recommends 8 Mbps for 1080p30. Instagram and TikTok will re-encode on upload regardless, so providing the highest quality source preserves the most detail. The file size for a 60-second clip at 8 Mbps is approximately 60 MB, well within all platform limits.
- **H.264 High Profile**: Universal compatibility across all platforms. HEVC/H.265 is not universally supported for upload.
- **AAC at 192 kbps**: Higher than the 128 kbps minimum ensures better audio quality after platform re-encoding.
- **30 fps**: All platforms accept 30 fps. 60 fps can be offered as an optional quality setting.
- **`+faststart`**: Moves the moov atom to the beginning of the file, enabling progressive download and faster playback start.

### ffmpeg Command

```bash
ffmpeg -y -i input.mp4 \
  -c:v libx264 -profile:v high -level:v 4.2 \
  -pix_fmt yuv420p \
  -b:v 8000k -maxrate 8000k -bufsize 16000k \
  -r 30 \
  -c:a aac -b:a 192k -ar 48000 -ac 2 \
  -movflags +faststart \
  -t 60 \
  output_universal.mp4
```

## Current Implementation Gap

The existing `exporter.py` has three separate presets with different bitrates:
- Instagram: 3,500 kbps video, 128k audio
- YouTube: 8,000 kbps video, 192k audio
- TikTok: 4,000 kbps video, 128k audio

The recommendation is to add a `"universal"` preset that uses YouTube's bitrate (highest quality source) since all platforms will re-encode on upload anyway. Higher quality input = better quality after platform re-encoding.

## Implementation Recommendations

1. Add a `"universal"` key to `PLATFORM_PRESETS` in `exporter.py` using the specs above.
2. Update the frontend to offer a single "Export for All Platforms" button that uses the universal preset.
3. Keep per-platform presets available as an "Advanced Export" option for users who want optimized file sizes.
4. Set `max_duration` to 60 seconds by default (YouTube Shorts limit), but allow override since Instagram supports longer Reels.

## Sources

- [TikTok Video Size & Dimensions Guide (2026)](https://postfa.st/sizes/tiktok/video)
- [Instagram Video Sizes, Dimensions & Formats in 2026](https://www.socialpilot.co/instagram-marketing/instagram-video-size-specifications)
- [Social Media Video Specs](https://www.sendible.com/insights/social-media-video-specs)
- [Best Video Format & Codec for Social Media](https://pixflow.net/blog/the-creators-cheat-sheet-best-video-formats-codecs-for-social-media/)
- [Master Your Shorts: Export Settings Guide](https://aaapresets.com/blogs/premiere-pro-blog-series-editing-tips-transitions-luts-guide/master-your-shorts-the-ultimate-guide-to-export-settings-for-instagram-reels-tiktok-youtube-shorts-in-2025-extended-edition)
- [YouTube Recommended Upload Encoding Settings](https://support.google.com/youtube/answer/1722171?hl=en)

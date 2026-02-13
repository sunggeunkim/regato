import subprocess
from pathlib import Path

from app.models import Word


def _pick_font() -> str:
    """Pick a font that supports CJK characters, falling back to Arial."""
    try:
        result = subprocess.run(
            ["fc-list", ":lang=ko", "-f", "%{family}\n"],
            capture_output=True, text=True, timeout=5,
        )
        for line in result.stdout.strip().splitlines():
            family = line.split(",")[0].strip()
            if family:
                return family
    except (subprocess.SubprocessError, FileNotFoundError):
        pass
    return "Arial"


def _format_ass_time(seconds: float) -> str:
    """Format seconds as ASS timestamp (H:MM:SS.cc)."""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _generate_ass_file(
    words: list[Word],
    video_width: int = 1080,
    video_height: int = 1920,
) -> str:
    """Generate ASS subtitle file with word-level karaoke-style highlighting."""
    font = _pick_font()
    header = f"""[Script Info]
Title: Auto Captions
ScriptType: v4.00+
PlayResX: {video_width}
PlayResY: {video_height}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},72,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,2,40,40,180,0

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    events = []
    chunk_size = 4

    for i in range(0, len(words), chunk_size):
        chunk = words[i : i + chunk_size]
        if not chunk:
            continue

        chunk_start = chunk[0].start
        chunk_end = chunk[-1].end

        # Build text with karaoke tags for per-word timing
        parts = []
        for w in chunk:
            dur_cs = int((w.end - w.start) * 100)
            parts.append(f"{{\\kf{dur_cs}}}{w.text}")

        text = " ".join(parts)
        start_ts = _format_ass_time(chunk_start)
        end_ts = _format_ass_time(chunk_end)
        events.append(f"Dialogue: 0,{start_ts},{end_ts},Default,,0,0,0,,{text}")

    return header + "\n".join(events)


def burn_captions(video_path: Path, words: list[Word], output_path: Path) -> Path:
    """Burn word-level captions into the video using ASS subtitles."""
    if not words:
        # No words to caption — just copy the file
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(video_path), "-c", "copy", str(output_path)],
            check=True,
            capture_output=True,
        )
        return output_path

    ass_path = output_path.with_suffix(".ass")
    ass_content = _generate_ass_file(words)
    ass_path.write_text(ass_content, encoding="utf-8")

    subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(video_path),
            "-vf", f"ass={ass_path}",
            "-c:v", "libx264", "-preset", "fast", "-crf", "18",
            "-c:a", "copy",
            str(output_path),
        ],
        check=True,
        capture_output=True,
    )
    return output_path

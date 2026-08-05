import re
import subprocess
from pathlib import Path

from app.models import Word
from app.services.ffmpeg_utils import FASTSTART_ARGS, run_ffmpeg, video_encode_args


# What the fonts installed on this machine answered, once. The answer cannot
# change while the process runs - fonts are installed into the image - and the
# asking is a process spawn plus a walk of the fontconfig cache. Every caption
# burn used to pay it: once per clip a job renders, once per segment of a story
# clip, and again on every re-caption and every captioned edit a user asks for.
# ``ffmpeg_utils`` caches its NVENC probe the same way and for the same reason.
_font: str | None = None


def pick_font() -> str:
    """The font the captions are set in, asked of this machine once."""
    global _font
    if _font is None:
        _font = _probe_font()
    return _font


def _probe_font() -> str:
    """Pick a font that supports CJK characters, falling back to Arial."""
    # Priority list of Korean fonts (most common/reliable first)
    korean_fonts = [
        "Noto Sans CJK KR",  # Debian fonts-noto-cjk (installed in the backend image)
        "Noto Sans KR",
        "Noto Serif KR",
        "Nanum Gothic",
        "Nanum Myeongjo",
        "Nanum Pen Script",
        "Nanum Brush Script",
        "Nanum Gothic Coding",
        "Malgun Gothic",
        "NanumGothic",
        "Gulim",
        "Dotum",
        "Batang",
        "Gungsuh",
        "Black Han Sans",
        "Do Hyeon",
        "Jua",
        "Gamja Flower",
        "Cute Font",
        "Dokdo",
        "East Sea Dokdo",
        "Gothic A1",
        "Gugi",
        "Hi Melody",
        "Kirang Haerang",
        "Poor Story",
        "Single Day",
        "Song Myung",
        "Stylish",
        "Sunflower",
        "Yeon Sung",
        "UnDotum",
    ]

    try:
        result = subprocess.run(
            ["fc-list", ":lang=ko", "-f", "%{family}\n"],
            capture_output=True, text=True, timeout=5,
        )
        available_fonts = set()
        for line in result.stdout.strip().splitlines():
            family = line.split(",")[0].strip()
            if family:
                available_fonts.add(family)

        # Prefer our known Korean fonts in order
        for font in korean_fonts:
            if font in available_fonts:
                return font

        # Return first available Korean font
        if available_fonts:
            return next(iter(available_fonts))
    except (subprocess.SubprocessError, FileNotFoundError):
        pass

    return "Arial"


def _format_ass_time(seconds: float) -> str:
    """Format seconds as ASS timestamp (H:MM:SS.cc)."""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _hex_to_ass_color(hex_color: str) -> str:
    """Convert #RRGGBB to ASS &H00BBGGRR format."""
    hex_color = hex_color.lstrip("#")
    if len(hex_color) != 6:
        return "&H00FFFFFF"
    r, g, b = int(hex_color[0:2], 16), int(hex_color[2:4], 16), int(hex_color[4:6], 16)
    return f"&H00{b:02X}{g:02X}{r:02X}"


FONT_SIZE_MAP = {"small": 56, "medium": 72, "large": 88}
POSITION_MAP = {
    "bottom": (2, 210),   # Alignment, MarginV
    "center": (5, 0),
    "top": (8, 100),
}


def build_ass(
    words: list[Word],
    video_width: int = 1080,
    video_height: int = 1920,
    caption_style: dict | None = None,
) -> str:
    """Build the ASS subtitle document for word-level karaoke-style captions.

    Pure given an explicit ``font_family`` — only the ``"auto"`` font path probes
    ``fc-list`` (and gracefully falls back to Arial). This is the unit-test surface
    for caption rendering: karaoke/pop/none animations, colours, outline, position.
    """
    style = caption_style or {}

    # Font
    font_family = style.get("font_family", "auto")
    font = pick_font() if font_family == "auto" else font_family
    font = re.sub(r'[,\n\r\\{}]', '', font)

    # Size
    font_size = FONT_SIZE_MAP.get(style.get("font_size", "medium"), 72)

    # Color
    primary_color = _hex_to_ass_color(style.get("font_color", "#FFFFFF"))
    secondary_color = "&H0000FFFF"
    outline_color = "&H00000000"

    # Background color with opacity
    bg_hex = style.get("background_color", "#000000")
    bg_opacity = style.get("background_opacity", 0.8)

    # Convert background color to ASS format with opacity
    # ASS opacity is inverted: 00 = opaque, FF = transparent
    # So we need to convert opacity (0.0-1.0) to ASS alpha (FF-00)
    if bg_hex == "#00000000" or bg_opacity == 0:
        # Fully transparent
        back_color = "&H00000000"
    else:
        # Convert hex color and apply opacity
        bg_hex_clean = bg_hex.lstrip("#")
        if len(bg_hex_clean) >= 6:
            r, g, b = int(bg_hex_clean[0:2], 16), int(bg_hex_clean[2:4], 16), int(bg_hex_clean[4:6], 16)
            # ASS alpha: 00 = opaque, FF = transparent
            ass_alpha = int((1.0 - bg_opacity) * 255)
            back_color = f"&H{ass_alpha:02X}{b:02X}{g:02X}{r:02X}"
        else:
            back_color = "&H80000000"  # Default semi-transparent black

    # Outline / Shadow
    outline_style_name = style.get("outline_style", "both")
    if outline_style_name == "none":
        outline_val, shadow_val = 0, 0
    elif outline_style_name == "outline":
        outline_val, shadow_val = 4, 0
    elif outline_style_name == "shadow":
        outline_val, shadow_val = 0, 3
    else:  # both
        outline_val, shadow_val = 4, 2

    # Position
    position_name = style.get("position", "bottom")
    if position_name == "custom":
        offset_px = int(style.get("position_offset_px") or 210)
        offset_px = max(0, min(offset_px, video_height))
        alignment, margin_v = 2, offset_px
    else:
        alignment, margin_v = POSITION_MAP.get(position_name, (2, 210))

    # Animation type
    animation = style.get("animation", "karaoke")

    header = f"""[Script Info]
Title: Auto Captions
ScriptType: v4.00+
PlayResX: {video_width}
PlayResY: {video_height}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},{font_size},{primary_color},{secondary_color},{outline_color},{back_color},-1,0,0,0,100,100,0,0,1,{outline_val},{shadow_val},{alignment},40,40,{margin_v},0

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

        parts = []
        if animation == "karaoke":
            for w in chunk:
                dur_cs = int((w.end - w.start) * 100)
                parts.append(f"{{\\kf{dur_cs}}}{w.text}")
        elif animation == "pop":
            for w in chunk:
                dur_cs = int((w.end - w.start) * 100)
                word_offset_cs = int((w.start - chunk_start) * 100)
                parts.append(
                    f"{{\\fscx0\\fscy0\\t({word_offset_cs},{word_offset_cs + 5},\\fscx100\\fscy100)\\kf{dur_cs}}}{w.text}"
                )
        else:  # none
            for w in chunk:
                parts.append(w.text)

        text = " ".join(parts)
        start_ts = _format_ass_time(chunk_start)
        end_ts = _format_ass_time(chunk_end)
        events.append(f"Dialogue: 0,{start_ts},{end_ts},Default,,0,0,0,,{text}")

    return header + "\n".join(events)


def build_caption_command(video_path: Path, ass_path: Path, output_path: Path) -> list[str]:
    """Build the ffmpeg argv that burns an ASS subtitle file into the video."""
    return [
        "ffmpeg", "-y", "-i", str(video_path),
        "-vf", f"ass={ass_path}",
        *video_encode_args(),
        "-c:a", "copy",
        *FASTSTART_ARGS,
        str(output_path),
    ]


def burn_captions(
    video_path: Path,
    words: list[Word],
    output_path: Path,
    caption_style: dict | None = None,
) -> Path:
    """Burn word-level captions into the video using ASS subtitles."""
    if not words:
        run_ffmpeg([
            "ffmpeg", "-y", "-i", str(video_path), "-c", "copy",
            *FASTSTART_ARGS, str(output_path),
        ])
        return output_path

    ass_path = output_path.with_suffix(".ass")
    ass_path.write_text(build_ass(words, caption_style=caption_style), encoding="utf-8")

    run_ffmpeg(build_caption_command(video_path, ass_path, output_path))
    return output_path

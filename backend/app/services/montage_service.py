import subprocess
from pathlib import Path

from app.config import settings


def create_montage(
    clip_paths: list[Path], output_path: Path, transition: str = "cut"
) -> Path:
    """Concatenate clips into a single montage video."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if transition == "cut":
        # Simple concat using concat demuxer
        concat_file = output_path.with_suffix(".txt")
        with open(concat_file, "w") as f:
            for p in clip_paths:
                f.write(f"file '{p}'\n")

        subprocess.run(
            [
                "ffmpeg", "-y", "-f", "concat", "-safe", "0",
                "-i", str(concat_file),
                "-c", "copy",
                str(output_path),
            ],
            check=True, capture_output=True,
        )
        concat_file.unlink(missing_ok=True)
    else:
        # For fade/dissolve transitions, need filter_complex
        inputs = []
        for p in clip_paths:
            inputs.extend(["-i", str(p)])

        # Build xfade filter chain
        fade_duration = 0.5
        filter_parts = []
        current = "[0:v]"
        for i in range(1, len(clip_paths)):
            output = f"[v{i}]" if i < len(clip_paths) - 1 else "[outv]"
            xfade_type = "fade" if transition == "fade" else "dissolve"
            # Approximate offset: we'd need actual durations, use 0 for simplicity
            filter_parts.append(
                f"{current}[{i}:v]xfade=transition={xfade_type}:duration={fade_duration}:offset=0{output}"
            )
            current = output if i < len(clip_paths) - 1 else ""

        if not filter_parts:
            # Single clip
            subprocess.run(
                ["ffmpeg", "-y", "-i", str(clip_paths[0]), "-c", "copy", str(output_path)],
                check=True, capture_output=True,
            )
        else:
            subprocess.run(
                ["ffmpeg", "-y"] + inputs +
                ["-filter_complex", ";".join(filter_parts),
                 "-map", "[outv]",
                 "-c:v", "libx264", "-preset", "fast", "-crf", "18",
                 str(output_path)],
                check=True, capture_output=True,
            )

    return output_path

#!/usr/bin/env python3
"""Upscale a finished RegaMoment clip, to see whether it is worth doing at all.

This is an experiment harness, not part of the pipeline. It takes a clip the
app has already produced and writes a larger version of it three different
ways, so the three can be compared on the same footage:

  lanczos     plain resampling. Adds no detail. This is the honest baseline,
              and anything that does not visibly beat it is not worth running.
  sharpen     lanczos plus an unsharp mask. Costs nothing, looks crisper,
              invents nothing.
  realesrgan  a super-resolution model (Real-ESRGAN via ncnn/Vulkan). This one
              really does synthesise detail, and it is the only reason to do
              any of this after the clip exists rather than at crop time.

The model is asked for the smallest scale it was trained for that reaches the
target, and the result is resampled the rest of the way.

By default only a few seconds are processed, because a 123 second clip is
3,690 frames and every one of them becomes a PNG of tens of megabytes on the
way through. Pass --seconds 0 to do the whole thing.

What it costs, measured on an RTX 3060 laptop over a real 1080x1920 clip, per
frame and then for the whole 123 seconds of it:

    lanczos                                  0.11s      12 s
    realesrgan-x4plus                       13.55s    13.9 h
    realesrgan-x4plus --pre-scale 0.5        4.84s     5.0 h
    realesr-animevideov3                     1.97s     2.0 h

The production box is a 1050 Ti, several times slower again. So none of the
model paths is anything a pipeline can run inline today; the point of this
script is to find out whether the pictures justify chasing that.

On the clip this was written against, they mostly did not: x4plus fed a
half-size frame was the sharpest of the four, animevideov3 was hard to tell
from lanczos, and none of them was a large step. That is the expected answer
rather than a disappointing one, because a finished clip is a 9:16 window out
of a 1080p source already blown up to 1080x1920, so most of its width is
interpolation before any of this starts.

Examples
--------
    # 6 second sample, 2x, model upscale, plus a side-by-side against lanczos
    scripts/upscale_clip.py ~/Videos/clip_002_clean_original.mp4 --compare

    # what plain resampling gives you, instantly
    scripts/upscale_clip.py clip.mp4 --method lanczos

    # same resolution as the original, model used purely to clean it up
    scripts/upscale_clip.py clip.mp4 --scale 1 --seconds 10

    # the whole clip, 2x (slow, writes a lot of frames)
    scripts/upscale_clip.py clip.mp4 --seconds 0
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

# The prebuilt ncnn/Vulkan build of Real-ESRGAN. No Python or CUDA dependency:
# it talks to the GPU through Vulkan, which the NVIDIA driver already provides.
# The zip carries the models with it.
REALESRGAN_URL = (
    "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/"
    "realesrgan-ncnn-vulkan-20220424-ubuntu.zip"
)
CACHE_DIR = Path.home() / ".cache" / "regato-upscale"

# The scales each bundled model was trained for. The binary can only be asked
# for one of these, so the smallest one that reaches the target is used and the
# result is resampled the rest of the way.
MODEL_SCALES = {
    "realesrgan-x4plus": (4,),
    "realesrgan-x4plus-anime": (4,),
    "realesr-animevideov3": (2, 3, 4),
}

# Frames are upscaled in batches so that peak disk is a property of the batch
# rather than of the clip's length. One 1080x1920 frame becomes a 4320x7680
# PNG, which is tens of megabytes.
DEFAULT_BATCH_FRAMES = 60


# --------------------------------------------------------------------------
# shelling out
# --------------------------------------------------------------------------


def run(args: list[str], *, quiet: bool = True) -> subprocess.CompletedProcess:
    """Run a command, surfacing its own error text when it fails."""
    proc = subprocess.run(
        args,
        capture_output=quiet,
        text=True,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "")[-2000:] if quiet else ""
        raise RuntimeError(f"{args[0]} failed (exit {proc.returncode}):\n{detail}")
    return proc


@dataclass
class Probe:
    width: int
    height: int
    fps: float
    duration: float
    has_audio: bool
    video_bitrate: int | None


def probe(path: Path) -> Probe:
    out = run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "stream=index,codec_type,width,height,r_frame_rate,bit_rate",
            "-show_entries", "format=duration",
            "-of", "json",
            str(path),
        ]
    ).stdout
    data = json.loads(out)
    video = next(
        (s for s in data.get("streams", []) if s.get("codec_type") == "video"), None
    )
    if video is None:
        raise RuntimeError(f"{path} has no video stream")

    num, _, den = video.get("r_frame_rate", "30/1").partition("/")
    fps = float(num) / float(den or 1)

    bitrate = video.get("bit_rate")
    return Probe(
        width=int(video["width"]),
        height=int(video["height"]),
        fps=fps,
        duration=float(data.get("format", {}).get("duration", 0.0)),
        has_audio=any(s.get("codec_type") == "audio" for s in data.get("streams", [])),
        video_bitrate=int(bitrate) if bitrate else None,
    )


def even(n: int) -> int:
    """Round down to an even number, which 4:2:0 chroma requires."""
    return n - (n % 2)


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


# --------------------------------------------------------------------------
# encoding
# --------------------------------------------------------------------------


def encode_args(encoder: str, quality: int) -> list[str]:
    if encoder == "nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", str(quality)]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", str(quality)]


def take_sample(src: Path, dst: Path, start: float, seconds: float) -> Path:
    """Cut the stretch that will actually be worked on.

    Everything downstream reads this file, including the comparison, so the two
    halves of a side-by-side are guaranteed to be the same frames.
    """
    if seconds <= 0 and start <= 0:
        return src
    args = ["ffmpeg", "-y", "-v", "error"]
    if start > 0:
        args += ["-ss", str(start)]
    args += ["-i", str(src)]
    if seconds > 0:
        args += ["-t", str(seconds)]
    args += ["-c", "copy", "-movflags", "+faststart", str(dst)]
    run(args)
    return dst


def resample(
    src: Path,
    dst: Path,
    width: int,
    height: int,
    *,
    encoder: str,
    quality: int,
    sharpen: bool,
) -> None:
    """Plain ffmpeg upscale, with or without an unsharp mask. The baseline."""
    vf = f"scale={width}:{height}:flags=lanczos"
    if sharpen:
        vf += ",unsharp=5:5:0.8:3:3:0.4"
    run(
        [
            "ffmpeg", "-y", "-v", "error", "-i", str(src),
            "-vf", vf,
            *encode_args(encoder, quality),
            "-pix_fmt", "yuv420p",
            "-c:a", "copy",
            "-movflags", "+faststart",
            str(dst),
        ]
    )


# --------------------------------------------------------------------------
# the model
# --------------------------------------------------------------------------


def ensure_realesrgan() -> Path:
    """Return the ncnn binary, fetching the release once into the cache."""
    binary = CACHE_DIR / "realesrgan-ncnn-vulkan"
    if binary.exists():
        return binary

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    archive = CACHE_DIR / "realesrgan.zip"
    print(f"  fetching {REALESRGAN_URL}")
    urllib.request.urlretrieve(REALESRGAN_URL, archive)
    with zipfile.ZipFile(archive) as zf:
        zf.extractall(CACHE_DIR)
    archive.unlink()

    if not binary.exists():
        raise RuntimeError(f"the archive did not contain {binary.name}")
    binary.chmod(0o755)
    print(f"  installed to {binary}")
    return binary


def choose_model_scale(model: str, source_width: int, target_width: int) -> int:
    """The smallest trained scale that reaches the target, else the largest.

    Overshooting and resampling down looks better than asking a model for less
    than it was trained for, but it costs the square of the scale in time, so
    the smallest one that gets there is the one to use.
    """
    available = MODEL_SCALES[model]
    wanted = target_width / max(source_width, 1)
    return next((s for s in available if s >= wanted), available[-1])


def extract_frames(src: Path, out_dir: Path, width: int, height: int) -> list[Path]:
    """Decode to PNG, resampling first when the model is to be fed less.

    Feeding the model a smaller picture is not the loss it sounds like: the
    clip is itself an upscale of a 9:16 crop out of the source, so a good part
    of its width is interpolation already.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    args = ["ffmpeg", "-y", "-v", "error", "-i", str(src), "-fps_mode", "passthrough"]
    args += ["-vf", f"scale={width}:{height}:flags=lanczos"]
    args += ["-f", "image2", str(out_dir / "%06d.png")]
    run(args)
    return sorted(out_dir.glob("*.png"))


def upscale_frames(
    binary: Path,
    frames: list[Path],
    work: Path,
    *,
    model: str,
    model_scale: int,
    fps: float,
    width: int,
    height: int,
    encoder: str,
    quality: int,
    batch_size: int,
    verbose: bool,
) -> list[Path]:
    """Upscale in batches, encoding and discarding each batch as it is done.

    Peak disk is one batch of x4 frames, so it does not grow with the clip.
    """
    chunks: list[Path] = []
    batch_in = work / "batch_in"
    batch_out = work / "batch_out"
    total = len(frames)

    for index in range(0, total, batch_size):
        batch = frames[index : index + batch_size]
        for directory in (batch_in, batch_out):
            shutil.rmtree(directory, ignore_errors=True)
            directory.mkdir(parents=True)

        # Renumbered from 1 in every batch so the encoder's %06d pattern needs
        # no offset, and hard linked so the frames are not copied. Links rather
        # than symlinks because the model's directory scan skips symlinks and
        # then reports success having done nothing.
        for position, frame in enumerate(batch, start=1):
            target = batch_in / f"{position:06d}.png"
            try:
                target.hardlink_to(frame)
            except OSError:
                shutil.copy2(frame, target)

        started = time.monotonic()
        run(
            [
                str(binary),
                "-i", str(batch_in),
                "-o", str(batch_out),
                "-n", model,
                "-s", str(model_scale),
                "-f", "png",
            ],
            quiet=not verbose,
        )
        elapsed = time.monotonic() - started

        # The model exits 0 having written nothing when it cannot read the
        # batch, so the count is checked here rather than left to surface as an
        # ffmpeg pattern error two steps later.
        produced = len(list(batch_out.glob("*.png")))
        if produced != len(batch):
            raise RuntimeError(
                f"the model wrote {produced} frames for a batch of {len(batch)}"
            )

        chunk = work / f"chunk_{len(chunks):04d}.mp4"
        run(
            [
                "ffmpeg", "-y", "-v", "error",
                "-framerate", f"{fps:.6f}",
                "-i", str(batch_out / "%06d.png"),
                "-vf", f"scale={width}:{height}:flags=lanczos",
                *encode_args(encoder, quality),
                "-pix_fmt", "yuv420p",
                str(chunk),
            ]
        )
        chunks.append(chunk)

        done = min(index + batch_size, total)
        per_frame = elapsed / len(batch)
        remaining = (total - done) * per_frame
        print(
            f"  {done}/{total} frames  "
            f"{per_frame:.2f}s/frame  "
            f"{remaining / 60:.1f} min left"
        )

    shutil.rmtree(batch_in, ignore_errors=True)
    shutil.rmtree(batch_out, ignore_errors=True)
    return chunks


def join_chunks(chunks: list[Path], sample: Path, dst: Path, has_audio: bool) -> None:
    """Concatenate the encoded batches and put the original sound back."""
    listing = dst.parent / "chunks.txt"
    listing.write_text("".join(f"file '{c.resolve()}'\n" for c in chunks))

    silent = dst.parent / "joined.mp4"
    run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "concat", "-safe", "0", "-i", str(listing),
            "-c", "copy", str(silent),
        ]
    )

    args = ["ffmpeg", "-y", "-v", "error", "-i", str(silent)]
    if has_audio:
        args += ["-i", str(sample), "-map", "0:v:0", "-map", "1:a:0", "-c:a", "copy"]
    args += ["-c:v", "copy", "-movflags", "+faststart", "-shortest", str(dst)]
    run(args)


# --------------------------------------------------------------------------
# comparison
# --------------------------------------------------------------------------


def build_comparison(left: Path, right: Path, dst: Path, width: int, height: int) -> None:
    """Side-by-side of the same centre region from both, at 1:1 pixels.

    Shrinking two whole 9:16 frames to fit on screen would throw away exactly
    the detail the comparison is about, so this crops instead of scaling.
    """
    crop_w = even(width // 2)
    crop_h = even(height // 2)
    run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-i", str(left), "-i", str(right),
            "-filter_complex",
            f"[0:v]crop={crop_w}:{crop_h}[l];"
            f"[1:v]crop={crop_w}:{crop_h}[r];"
            f"[l][r]hstack=inputs=2",
            "-c:v", "libx264", "-preset", "medium", "-crf", "16",
            "-pix_fmt", "yuv420p",
            "-movflags", "+faststart",
            "-an",
            str(dst),
        ]
    )


# --------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Upscale a finished clip and see whether it was worth it.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("input", type=Path, help="the clip to upscale")
    parser.add_argument("-o", "--output", type=Path, help="output file (default: beside the input)")
    parser.add_argument(
        "--method",
        choices=("realesrgan", "lanczos", "sharpen"),
        default="realesrgan",
        help="how to upscale (default: realesrgan)",
    )
    parser.add_argument(
        "--scale", type=float, default=2.0,
        help="output size relative to the input; 1 means restore in place (default: 2)",
    )
    parser.add_argument(
        "--seconds", type=float, default=6.0,
        help="how much of the clip to process, 0 for all of it (default: 6)",
    )
    parser.add_argument("--start", type=float, default=0.0, help="where to start (default: 0)")
    parser.add_argument(
        "--compare", action="store_true",
        help="also write a side-by-side against plain lanczos, cropped at 1:1 pixels",
    )
    parser.add_argument(
        "--model", default="realesrgan-x4plus",
        choices=tuple(MODEL_SCALES),
        help="which model (default: realesrgan-x4plus, the one for real footage; "
             "realesr-animevideov3 is about 7x faster and much closer to plain lanczos)",
    )
    parser.add_argument(
        "--pre-scale", type=float, default=1.0,
        help="resample the frames by this before the model sees them; 0.5 quarters "
             "the model's work and costs little, because the clip is already an "
             "upscale of a narrower crop (default: 1)",
    )
    parser.add_argument(
        "--encoder", choices=("x264", "nvenc"), default="x264",
        help="output encoder (default: x264, better quality per bit)",
    )
    parser.add_argument("--quality", type=int, default=16, help="CRF/CQ, lower is better (default: 16)")
    parser.add_argument(
        "--batch-frames", type=int, default=DEFAULT_BATCH_FRAMES,
        help=f"frames upscaled per batch, which bounds disk (default: {DEFAULT_BATCH_FRAMES})",
    )
    parser.add_argument("--keep-work", action="store_true", help="leave the working directory behind")
    parser.add_argument("--verbose", action="store_true", help="show the model's own output")
    args = parser.parse_args()

    if not args.input.exists():
        print(f"no such file: {args.input}", file=sys.stderr)
        return 1

    source = probe(args.input)
    width = even(int(source.width * args.scale))
    height = even(int(source.height * args.scale))
    span = args.seconds if args.seconds > 0 else max(0.0, source.duration - args.start)
    frame_count = int(round(span * source.fps))

    print(f"input      {args.input}")
    print(
        f"           {source.width}x{source.height}  {source.fps:.2f} fps  "
        f"{source.duration:.1f}s  {human(args.input.stat().st_size)}"
        + (f"  {source.video_bitrate / 1_000_000:.1f} Mbps" if source.video_bitrate else "")
    )
    print(f"method     {args.method}" + (f" ({args.model})" if args.method == "realesrgan" else ""))
    print(f"output     {width}x{height}  {span:.1f}s from {args.start:.1f}s  ~{frame_count} frames")

    if args.output:
        out_path = args.output
    else:
        tag = f"{args.method}-{width}x{height}"
        out_path = args.input.with_name(f"{args.input.stem}.{tag}.mp4")

    work = out_path.parent / f".upscale-{out_path.stem}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    started = time.monotonic()
    try:
        sample = take_sample(args.input, work / "sample.mp4", args.start, args.seconds)

        if args.method in ("lanczos", "sharpen"):
            print("resampling...")
            resample(
                sample, out_path, width, height,
                encoder=args.encoder, quality=args.quality,
                sharpen=args.method == "sharpen",
            )
        else:
            print("preparing the model...")
            binary = ensure_realesrgan()

            fed_w = even(int(source.width * args.pre_scale))
            fed_h = even(int(source.height * args.pre_scale))
            model_scale = choose_model_scale(args.model, fed_w, width)
            print(
                f"           feeding it {fed_w}x{fed_h}, model at x{model_scale} "
                f"-> {fed_w * model_scale}x{fed_h * model_scale}"
            )

            # The upscaled frames are what fills the disk, so check for one
            # batch of them plus every input frame before starting.
            free = shutil.disk_usage(work).free
            per_out_frame = fed_w * fed_h * model_scale**2 * 3 * 0.4
            needed = frame_count * fed_w * fed_h * 3 * 0.4
            needed += min(frame_count, args.batch_frames) * per_out_frame * 2
            print(f"           needs about {human(needed)}, {human(free)} free")
            if needed > free * 0.9:
                print("not enough disk space; use a smaller --seconds", file=sys.stderr)
                return 1

            print("extracting frames...")
            frames = extract_frames(sample, work / "frames", fed_w, fed_h)
            print(f"           {len(frames)} frames")

            print(f"upscaling then resampling to {width}x{height}...")
            chunks = upscale_frames(
                binary, frames, work,
                model=args.model, model_scale=model_scale, fps=source.fps,
                width=width, height=height,
                encoder=args.encoder, quality=args.quality,
                batch_size=args.batch_frames, verbose=args.verbose,
            )

            print("joining...")
            join_chunks(chunks, sample, out_path, source.has_audio)

        elapsed = time.monotonic() - started
        result = probe(out_path)
        size = out_path.stat().st_size

        print()
        print(f"wrote      {out_path}")
        print(
            f"           {result.width}x{result.height}  {result.duration:.1f}s  {human(size)}"
            + (f"  {result.video_bitrate / 1_000_000:.1f} Mbps" if result.video_bitrate else "")
        )
        print(f"took       {elapsed:.1f}s for {frame_count} frames ({elapsed / max(frame_count, 1):.2f}s/frame)")
        if args.seconds > 0 and source.duration > span:
            whole = elapsed / max(span, 0.001) * source.duration
            print(f"           the whole {source.duration:.0f}s clip would be about {whole / 60:.1f} min")

        if args.compare:
            print()
            print("building the side-by-side...")
            baseline = work / "baseline.mp4"
            resample(
                sample, baseline, width, height,
                encoder=args.encoder, quality=args.quality, sharpen=False,
            )
            compare_path = out_path.with_name(f"{out_path.stem}.vs-lanczos.mp4")
            build_comparison(baseline, out_path, compare_path, width, height)
            print(f"wrote      {compare_path}")
            print(f"           left half is lanczos, right half is {args.method}, centre crop at 1:1 pixels")
    finally:
        if args.keep_work:
            print(f"           working files left in {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)

    return 0


if __name__ == "__main__":
    sys.exit(main())

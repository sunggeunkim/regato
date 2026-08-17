#!/usr/bin/env bash
#
# Download a YouTube video at full resolution, audio included.
#
# YouTube Studio's download button hands back a 720p re-encode, and a bare
# yt-dlp call on a machine without ffmpeg quietly does the same thing: every
# rung above 360p is delivered as a video-only DASH stream with its audio
# alongside it, so without something to merge the two yt-dlp falls back to the
# best pre-muxed format - and YouTube's pre-muxed ladder stops at 720p.
#
# Usage:
#   ./download-video.sh URL [-h HEIGHT] [-o OUTDIR] [-l] [-n]
#
#   -h HEIGHT   vertical resolution to take: 1080 (default), 720, 480, 360...
#               Takes that rung exactly when the video has it, and the best one
#               below it when it does not.
#   -o OUTDIR   where to write (default: ~/Downloads)
#   -l          list the video's format ladder and stop
#   -n          dry run: resolve the format and filename, download nothing
#
# Examples:
#   ./download-video.sh https://youtube.com/live/CrJHB7hcyS4
#   ./download-video.sh https://youtube.com/live/CrJHB7hcyS4 -h 720
#   ./download-video.sh https://youtu.be/abc123 -l

set -euo pipefail

height=1080
outdir="$HOME/Downloads"
list_formats=0
dry_run=0
url=""

usage() {
    sed -n '3,25p' "$0" | sed 's/^# \{0,1\}//'
    exit "${1:-1}"
}

while [ $# -gt 0 ]; do
    case "$1" in
        -h) height="$2"; shift 2 ;;
        -o) outdir="$2"; shift 2 ;;
        -l) list_formats=1; shift ;;
        -n) dry_run=1; shift ;;
        --help) usage 0 ;;
        -*) echo "unknown option: $1" >&2; usage ;;
        *)
            if [ -n "$url" ]; then
                echo "give one URL, got a second: $1" >&2
                exit 1
            fi
            url="$1"; shift ;;
    esac
done

[ -n "$url" ] || usage

require() {
    command -v "$1" >/dev/null 2>&1 || {
        echo "$1 not found. Install it with: $2" >&2
        exit 1
    }
}

require yt-dlp "pipx install yt-dlp   (or: python3 -m pip install --user -U yt-dlp)"
require ffmpeg "sudo apt install ffmpeg"

# YouTube's player is behind JavaScript now, and yt-dlp enables only deno by
# default. With no runtime at all the extraction intermittently comes back with
# the adaptive ladder missing entirely - nothing but the 360p pre-muxed format -
# so hand it node if this machine has one.
js_args=()
if command -v node >/dev/null 2>&1; then
    js_args=(--js-runtimes "node:$(command -v node)")
elif ! command -v deno >/dev/null 2>&1; then
    echo "note: no node or deno on PATH - yt-dlp may come back with only the 360p" >&2
    echo "      format on some videos. Installing node makes this reliable." >&2
fi

# Fetch the one video the link names. A watch link copied out of a playlist
# carries "list=", and left alone yt-dlp downloads that playlist's first video
# instead - a different video under the name you asked for.
# ${arr[@]+"${arr[@]}"} rather than "${arr[@]}": under `set -u` a bash older
# than 4.4 treats an empty array as unset and aborts here.
if [ "$list_formats" -eq 1 ]; then
    exec yt-dlp ${js_args[@]+"${js_args[@]}"} --no-playlist -F "$url"
fi

mkdir -p "$outdir"

# Exact rung first, then the best one below it. Without the second branch a
# video that tops out at 720p would fail outright when asked for 1080p.
format="bv*[height=$height]+ba/bv*[height<=$height]+ba/b[height<=$height]/b"

# A stream's release_date is the day it aired; upload_date is the day YouTube
# finished processing it, which for a Sunday broadcast is often the Monday.
template="$outdir/%(release_date,upload_date)s %(title)s.%(ext)s"

yt_args=(
    -f "$format"
    --merge-output-format mp4
    --concurrent-fragments 4
    --trim-filenames 150
    --no-playlist
    -o "$template"
)

yt_args+=(${js_args[@]+"${js_args[@]}"})

if [ "$dry_run" -eq 1 ]; then
    yt_args+=(--simulate --print 'would download: %(format_id)s %(resolution)s %(filesize_approx)s bytes -> %(filename)s')
fi

echo "Downloading ${height}p into $outdir"
exec yt-dlp "${yt_args[@]}" "$url"

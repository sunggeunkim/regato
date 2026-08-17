<#
.SYNOPSIS
    Download a YouTube video at full resolution, audio included.

.DESCRIPTION
    YouTube Studio's download button hands back a 720p re-encode, and a bare
    yt-dlp call on a machine without ffmpeg quietly does the same thing: every
    rung above 360p is delivered as a video-only DASH stream with its audio
    alongside it, so without something to merge the two yt-dlp falls back to the
    best pre-muxed format - and YouTube's pre-muxed ladder stops at 720p.

    This takes the rung named by -Height and merges it to MP4.

.EXAMPLE
    .\Download-Video.ps1 https://youtube.com/live/CrJHB7hcyS4

.EXAMPLE
    .\Download-Video.ps1 https://youtube.com/live/CrJHB7hcyS4 -Height 720

.EXAMPLE
    .\Download-Video.ps1 https://youtu.be/abc123 -ListFormats
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$Url,

    [string]$OutDir = "$HOME\Downloads",

    # The vertical resolution you want: 1080, 720, 480, 360... Takes that rung
    # exactly when the video has it, and the best one below it when it does not,
    # because a video shot at 1080p has no 1440p to give you.
    # Run with -ListFormats to see what a given video actually offers.
    [Alias('MaxHeight')]
    [int]$Height = 1080,

    # Print the video's format ladder and stop, downloading nothing.
    [switch]$ListFormats,

    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

function Resolve-Tool {
    param([string]$Name, [string]$WingetId)

    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }

    # winget does not always shim a package onto PATH, and a terminal opened
    # before the install carries the old PATH anyway. Look where it unpacked
    # them before concluding they are missing.
    $root = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages'
    if (Test-Path $root) {
        $hit = Get-ChildItem $root -Recurse -Filter "$Name.exe" -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($hit) { return $hit.FullName }
    }

    throw "$Name not found. Install it with:  winget install --id $WingetId -e"
}

$ytdlp = Resolve-Tool -Name 'yt-dlp' -WingetId 'yt-dlp.yt-dlp'
$ffmpeg = Resolve-Tool -Name 'ffmpeg' -WingetId 'Gyan.FFmpeg'

# YouTube's player is behind JavaScript now, and yt-dlp enables only deno by
# default. With no runtime at all the extraction intermittently comes back with
# the adaptive ladder missing entirely - nothing but the 360p pre-muxed format -
# so hand it node if this machine has one.
$nodePath = $null
$nodeCmd = Get-Command node -ErrorAction SilentlyContinue
if ($nodeCmd) {
    $nodePath = $nodeCmd.Source
}
elseif (Test-Path 'C:\Program Files\nodejs\node.exe') {
    $nodePath = 'C:\Program Files\nodejs\node.exe'
}

$jsArgs = @()
if ($nodePath) {
    $jsArgs = @('--js-runtimes', "node:$nodePath")
}

if ($ListFormats) {
    & $ytdlp @jsArgs --no-playlist -F $Url
    exit $LASTEXITCODE
}

if (-not (Test-Path $OutDir)) {
    New-Item -ItemType Directory -Path $OutDir -Force | Out-Null
}

# Exact rung first, then the best one below it. Without the second branch a
# video that tops out at 720p would fail outright when asked for 1080p.
$format = "bv*[height=$Height]+ba/bv*[height<=$Height]+ba/b[height<=$Height]/b"

# A stream's release_date is the day it aired; upload_date is the day YouTube
# finished processing it, which for a Sunday broadcast is often the Monday.
$template = Join-Path $OutDir '%(release_date,upload_date)s %(title)s.%(ext)s'

$ytArgs = @(
    '-f', $format
    '--merge-output-format', 'mp4'
    '--ffmpeg-location', $ffmpeg
    '--concurrent-fragments', '4'
    '--trim-filenames', '150'
    # Fetch the one video the link names. A watch link copied out of a playlist
    # carries "list=", and left alone yt-dlp downloads that playlist's first
    # video instead - a different video under the name you asked for.
    '--no-playlist'
    '-o', $template
)

$ytArgs += $jsArgs

if ($DryRun) {
    $ytArgs += '--simulate'
    $ytArgs += @('--print', 'would download: %(format_id)s %(resolution)s %(filesize_approx)s bytes -> %(filename)s')
}

$ytArgs += $Url

Write-Host "Downloading ${Height}p into $OutDir" -ForegroundColor Cyan
& $ytdlp @ytArgs

if ($LASTEXITCODE -ne 0) {
    throw "yt-dlp exited with code $LASTEXITCODE"
}

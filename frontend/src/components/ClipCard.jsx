import { useState, useEffect, useRef } from "react";
import { Link } from "react-router-dom";
import VideoPreview from "./VideoPreview";
import CaptionSuggestion from "./CaptionSuggestion";
import UnifiedClipEditor from "./UnifiedClipEditor";
import CopyLinkButton from "./CopyLinkButton";
import { updateClip, getClipVersions, setActiveVersion as setActiveVersionAPI, deleteVersion } from "../api";
import { clipPath } from "../clipLink";

const PLATFORM_UPLOAD_URLS = {
  instagram: "https://www.instagram.com/",
  youtube: "https://www.youtube.com/upload",
  tiktok: "https://www.tiktok.com/upload",
  facebook: "https://www.facebook.com/",
};

const PLATFORM_LABELS = {
  instagram: "Instagram",
  youtube: "YouTube",
  tiktok: "TikTok",
  facebook: "Facebook",
  universal: "Universal",
};

const PLATFORM_POST_STYLES = {
  instagram:
    "bg-gradient-to-r from-purple-500 to-pink-500 hover:from-purple-600 hover:to-pink-600 text-white",
  youtube: "bg-red-600 hover:bg-red-700 text-white",
  tiktok: "bg-gray-900 hover:bg-black text-white",
  facebook: "bg-blue-600 hover:bg-blue-700 text-white",
};

// `showCopyLink` adds a button copying this clip's link, which opens the job
// page with the clip pinned at the top; `showOpenInJob` adds a link going
// there, for a card shown away from its job, as in the clip library.
export default function ClipCard({
  clip,
  jobId,
  selectable,
  selected,
  onToggleSelect,
  onClipUpdated,
  showCopyLink = false,
  showOpenInJob = false,
}) {
  const [copiedPlatform, setCopiedPlatform] = useState(null);
  const [sharingPlatform, setSharingPlatform] = useState(null);
  const [editing, setEditing] = useState(false);
  const [editTitle, setEditTitle] = useState(clip.title);
  const [editDesc, setEditDesc] = useState(clip.description);
  const [showCaption, setShowCaption] = useState(false);
  const [showUnifiedEditor, setShowUnifiedEditor] = useState(false);

  // Version management state
  const [showCaptions, setShowCaptions] = useState(false);
  const [activeVersion, setActiveVersion] = useState(null);
  const [versions, setVersions] = useState([]);
  const [loadingVersions, setLoadingVersions] = useState(true);
  const [showVersions, setShowVersions] = useState(false);
  const [deletingVersion, setDeletingVersion] = useState(null);
  const versionDropdownRef = useRef(null);

  // Close version dropdown on outside click
  useEffect(() => {
    if (!showVersions) return;
    const handleClickOutside = (e) => {
      if (versionDropdownRef.current && !versionDropdownRef.current.contains(e.target)) {
        setShowVersions(false);
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, [showVersions]);

  // Load versions on mount
  useEffect(() => {
    loadVersions();
  }, [clip.id]);

  const loadVersions = async () => {
    setLoadingVersions(true);
    try {
      const data = await getClipVersions(clip.id);
      setVersions(data.versions);
      setActiveVersion(data.active_version);
    } catch (err) {
      console.error("Failed to load versions:", err);
      setVersions([]);
    } finally {
      setLoadingVersions(false);
    }
  };

  const handleSelectVersion = async (versionName) => {
    try {
      await setActiveVersionAPI(clip.id, versionName);
      setActiveVersion(versionName);
      setShowCaptions(true); // Auto-enable captions when selecting version
    } catch (err) {
      console.error("Failed to set active version:", err);
    }
  };

  const handleDeleteVersion = async (e, versionName) => {
    e.stopPropagation();
    if (deletingVersion !== versionName) {
      // First click: arm confirmation
      setDeletingVersion(versionName);
      setTimeout(() => setDeletingVersion(null), 3000);
      return;
    }
    // Second click: actually delete
    try {
      const result = await deleteVersion(clip.id, versionName);
      setDeletingVersion(null);
      await loadVersions();
      setActiveVersion(result.active_version);
    } catch (err) {
      console.error("Failed to delete version:", err);
      setDeletingVersion(null);
    }
  };

  const formatTime = (seconds) => {
    const m = Math.floor(seconds / 60);
    const s = Math.floor(seconds % 60);
    return `${m}:${s.toString().padStart(2, "0")}`;
  };

  const handlePost = async (platform) => {
    const caption = `${clip.title}\n\n${clip.description}`;

    // Try Web Share API with file sharing (primarily mobile)
    if (navigator.canShare) {
      setSharingPlatform(platform);
      try {
        const response = await fetch(previewUrl, { credentials: "include" });
        const blob = await response.blob();
        const file = new File([blob], `${clip.title || "clip"}.mp4`, { type: "video/mp4" });

        if (navigator.canShare({ files: [file] })) {
          await navigator.share({ files: [file], title: clip.title, text: caption });
          setCopiedPlatform(platform);
          setTimeout(() => setCopiedPlatform(null), 2000);
          return;
        }
      } catch (err) {
        if (err.name === "AbortError") {
          // User cancelled the share sheet
          return;
        }
        // canShare not supported for files or other error — fall through to desktop flow
      } finally {
        setSharingPlatform(null);
      }
    }

    // Desktop fallback: download video + copy caption + open platform
    try {
      await navigator.clipboard.writeText(caption);
    } catch {
      // Clipboard API may fail in non-secure contexts; proceed anyway
    }

    const a = document.createElement("a");
    a.href = previewUrl;
    a.download = `${clip.title || "clip"}.mp4`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);

    window.open(PLATFORM_UPLOAD_URLS[platform], "_blank");
    setCopiedPlatform(platform);
    setTimeout(() => setCopiedPlatform(null), 2000);
  };

  const handleSaveEdit = async () => {
    if (clip.id) {
      await updateClip(clip.id, { title: editTitle, description: editDesc });
    }
    clip.title = editTitle;
    clip.description = editDesc;
    setEditing(false);
  };

  const handleEditorSave = () => {
    setShowUnifiedEditor(false);
    loadVersions(); // Reload versions after saving
    if (onClipUpdated) onClipUpdated();
  };

  // Determine preview video URL
  const clipName = `clip_${String(clip.index + 1).padStart(3, '0')}`;

  // A version has captions only when it carries a captioned render of its own.
  // `video_filename` is the old field name for the same thing.
  const versionCaptionedFilename = (version) =>
    version.captioned_filename || version.video_filename || null;

  // Get URLs based on active version or fallback to original
  //
  // The captioned view is the clip as it was finished: captions burned in, plus
  // any background music and intro/outro the job asked for. That is what the
  // render records as preview_url, and it is what the exports contain, so it is
  // what someone checking their clip needs to see. The clean view stays the bare
  // crop - "without captions" means without the decoration too, because no
  // undecorated captioned file is kept for the clip.
  let cleanVideoUrl = `/api/clips/${jobId}/${clipName}_cropped.mp4`; // Default fallback
  // Clips rendered before the preview got a file of its own have no preview_url
  // and no _preview.mp4, so they fall back to the captioned body they have
  // always played.
  let captionedVideoUrl =
    clip.preview_url || `/api/clips/${jobId}/${clipName}_captioned.mp4`;

  if (activeVersion) {
    const version = versions.find(v => v.name === activeVersion);
    if (version) {
      // Use version-specific files
      if (version.clean_filename) {
        cleanVideoUrl = `/api/clips/${jobId}/${version.clean_filename}`;
      }
      // Never fall back to the original render here: it would play a different
      // clip while claiming to be the version the user selected.
      const captionedFilename = versionCaptionedFilename(version);
      captionedVideoUrl = captionedFilename
        ? `/api/clips/${jobId}/${captionedFilename}`
        : null;
    }
  }

  // Current preview URL based on toggle
  const captionsShown = showCaptions && captionedVideoUrl !== null;
  const previewUrl = captionsShown ? captionedVideoUrl : cleanVideoUrl;

  return (
    <div className="bg-white border border-gray-200 rounded-lg">
      <div className="flex flex-col md:flex-row">
        {/* Checkbox for selection mode */}
        {selectable && (
          <div className="flex items-center px-3 pt-3 md:pt-0 md:pl-3">
            <input
              type="checkbox"
              checked={selected}
              onChange={onToggleSelect}
              className="rounded border-gray-300 text-blue-600 focus:ring-blue-500"
            />
          </div>
        )}

        {/* Video Preview with caption toggle */}
        <div className="md:w-64 flex-shrink-0">
          <VideoPreview src={previewUrl} />

          {/* Caption toggle */}
          {captionedVideoUrl !== null && (
            <label
              className="flex items-center gap-2 p-2 cursor-pointer bg-gray-50 hover:bg-gray-100 rounded-b"
              title="Toggle between captioned and clean video preview"
            >
              <input
                type="checkbox"
                checked={captionsShown}
                onChange={(e) => setShowCaptions(e.target.checked)}
                className="rounded border-gray-300 text-blue-600 focus:ring-blue-500"
              />
              <span className="text-xs text-gray-700 font-medium">
                Show Captions
              </span>
            </label>
          )}
        </div>

        {/* Clip Info */}
        <div className="flex-1 p-4">
          <div className="flex items-start justify-between">
            {editing ? (
              <div className="flex-1 space-y-2 mr-2">
                <input
                  value={editTitle}
                  onChange={(e) => setEditTitle(e.target.value)}
                  className="w-full text-sm bg-white border border-gray-300 rounded px-2 py-1 text-gray-900 focus:outline-none focus:border-blue-500"
                />
                <textarea
                  value={editDesc}
                  onChange={(e) => setEditDesc(e.target.value)}
                  rows={2}
                  className="w-full text-xs bg-white border border-gray-300 rounded px-2 py-1 text-gray-900 focus:outline-none focus:border-blue-500 resize-y"
                />
                <div className="flex gap-2">
                  <button onClick={handleSaveEdit} className="text-xs text-blue-600 hover:text-blue-700">Save</button>
                  <button onClick={() => setEditing(false)} className="text-xs text-gray-400 hover:text-gray-600">Cancel</button>
                </div>
              </div>
            ) : (
              <div>
                <h3
                  className="text-lg font-semibold text-gray-900 cursor-pointer hover:text-gray-600"
                  onClick={() => setEditing(true)}
                  title="Click to edit"
                >
                  {clip.title}
                </h3>
                <p className="text-sm text-gray-500 mt-1">{clip.description}</p>
              </div>
            )}
            <span className="bg-blue-50 text-blue-600 text-sm font-medium px-2 py-1 rounded">
              {clip.virality_score}/10
            </span>
          </div>

          <p className="text-xs text-gray-400 mt-2">
            {formatTime(clip.start_time)} - {formatTime(clip.end_time)} (
            {Math.round(clip.duration)}s)
            {clip.segments?.length > 1 && (
              <span className="ml-2 bg-gray-100 text-gray-600 px-1.5 py-0.5 rounded">
                {clip.segments.length} segments
              </span>
            )}
          </p>

          <p className="text-xs text-gray-400 mt-1 italic">{clip.reasoning}</p>

          {/* Download & Post buttons */}
          <div className="flex flex-wrap gap-2 mt-4">
            {/* Main download button (tied to current preview) */}
            <a
              href={previewUrl}
              download
              className="bg-blue-600 hover:bg-blue-700 text-white text-sm font-medium px-4 py-2 rounded-lg transition-colors"
              title={`Download ${captionsShown ? "captioned" : "clean"} version of this clip`}
            >
              📥 Download {captionsShown ? "With Captions" : "Clean"}
            </a>

            {showOpenInJob && (
              <Link
                to={clipPath(jobId, clip.id)}
                className="bg-gray-100 hover:bg-gray-200 text-gray-700 text-sm px-3 py-1.5 rounded transition-colors"
                title="Open this clip's job, with this clip at the top"
              >
                ↗ Open in job
              </Link>
            )}

            {showCopyLink && <CopyLinkButton jobId={jobId} clipId={clip.id} />}

            {/* Version history dropdown */}
            {versions.length > 0 && (
              <div className="relative" ref={versionDropdownRef}>
                <button
                  onClick={() => setShowVersions(!showVersions)}
                  className="bg-purple-50 hover:bg-purple-100 text-purple-700 text-sm px-3 py-1.5 rounded transition-colors border border-purple-200"
                  title="View and switch between saved versions of this clip"
                >
                  📜 Version History ({versions.length})
                </button>

                {showVersions && (
                  <div className="absolute top-full left-0 mt-1 bg-white border border-gray-200 rounded-lg shadow-lg z-10 min-w-[220px] max-h-64 overflow-y-auto">
                    {versions.map((version) => (
                      <div
                        key={version.name}
                        className={`flex items-center hover:bg-gray-50 ${
                          version.name === activeVersion ? 'bg-blue-50' : ''
                        }`}
                      >
                        <button
                          onClick={() => {
                            handleSelectVersion(version.name);
                            setShowVersions(false);
                          }}
                          className={`flex-1 text-left px-3 py-2 text-sm ${
                            version.name === activeVersion ? 'text-blue-700 font-medium' : ''
                          }`}
                          title={`Switch to version: ${version.name}`}
                        >
                          <div className="flex items-center justify-between">
                            <span>{version.name}</span>
                            {version.name === activeVersion && <span className="ml-2">✓</span>}
                          </div>
                          <div className="text-xs text-gray-500">
                            {new Date(version.created_at).toLocaleString()}
                          </div>
                          <div className="text-xs text-gray-500">
                            {versionCaptionedFilename(version) ? '🎬 With captions' : '🎬 Clean (no captions)'}
                          </div>
                        </button>
                        <button
                          onClick={(e) => handleDeleteVersion(e, version.name)}
                          className={`px-2 py-1 mr-1 text-xs rounded transition-colors ${
                            deletingVersion === version.name
                              ? 'bg-red-600 text-white'
                              : 'text-gray-400 hover:text-red-600 hover:bg-red-50'
                          }`}
                          title={deletingVersion === version.name ? 'Click again to confirm deletion' : `Delete version: ${version.name}`}
                        >
                          {deletingVersion === version.name ? 'Confirm?' : '✕'}
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {/* Subtitle download button */}
            <a
              href={`/api/clips/${clip.id}/subtitle?format=srt`}
              download
              className="bg-yellow-50 hover:bg-yellow-100 text-yellow-700 text-sm px-3 py-1.5 rounded transition-colors border border-yellow-200"
              title="Download subtitle file (SRT)"
            >
              📝 Subtitle File
            </a>

            {/* Platform sharing buttons */}
            {Object.entries(PLATFORM_UPLOAD_URLS).map(([platform]) => (
              <button
                key={platform}
                type="button"
                onClick={() => handlePost(platform)}
                disabled={sharingPlatform === platform}
                className={`text-sm px-3 py-1.5 rounded transition-colors ${PLATFORM_POST_STYLES[platform]} ${sharingPlatform === platform ? "opacity-70 cursor-wait" : ""}`}
                title={`Share this clip to ${PLATFORM_LABELS[platform]}`}
              >
                {sharingPlatform === platform
                  ? "Sharing..."
                  : copiedPlatform === platform
                    ? "✓ Shared!"
                    : `Share to ${PLATFORM_LABELS[platform]}`}
              </button>
            ))}
          </div>

          {/* Edit clip & Caption tools */}
          <div className="mt-3 flex items-center gap-3 flex-wrap">
            <button
              onClick={() => setShowUnifiedEditor(!showUnifiedEditor)}
              className="text-xs text-blue-600 hover:text-blue-700 font-medium"
              title="Edit clip boundaries, subtitles, and caption style"
            >
              {showUnifiedEditor ? "Close editor" : "Edit Clip"}
            </button>
            <button
              onClick={() => setShowCaption(!showCaption)}
              className="text-xs text-blue-600 hover:text-blue-700"
              title="Generate AI-powered social media caption for this clip"
            >
              {showCaption ? "Hide caption tools" : "Generate social caption"}
            </button>
          </div>
          {showCaption && <CaptionSuggestion clipId={clip.id} />}
        </div>
      </div>

      {/* Unified Clip Editor (expanded below card) */}
      {showUnifiedEditor && (
        <div className="px-4 pb-4">
          <UnifiedClipEditor
            clip={{ ...clip, job_id: jobId }}
            onSave={handleEditorSave}
            onClose={() => setShowUnifiedEditor(false)}
          />
        </div>
      )}
    </div>
  );
}

import { useState, useRef, useCallback, useEffect, useMemo } from "react";
import Timeline from "./Timeline";
import ThumbnailStrip from "./ThumbnailStrip";
import WordTimeline from "./WordTimeline";
import WordEditorSidebar from "./WordEditorSidebar";
import BottomSheet from "./BottomSheet";
import CaptionStyleEditor from "./CaptionStyleEditor";
import SegmentPanel from "./SegmentPanel";
import ClipTimeline from "./ClipTimeline";
import { trimClip, splitClip, editClipTranscript, getSourceVideoUrl, getClipTranscript, getTranscript, generateCaptionedEdit, getClipCaptionStyle, saveClipCaptionStyle } from "../api";
import {
  addSegmentAt,
  endCrossed,
  endParkedAt,
  moveSegment,
  nextPreviewStart,
  removeSegment,
  segmentsOf,
  sourceToClipTime,
  spliceEditedWords,
  splitRefusalReason,
  stoppedSegment,
  totalDuration,
  updateSegment,
  validationError,
  wordsInSegments,
  wordsInWindow,
  wordsWithinReach,
} from "../clipSegments";

// Utility functions from ClipEditor
function formatTimeInput(s) {
  const m = Math.floor(s / 60);
  const sec = (s % 60).toFixed(1);
  return `${m}:${sec.padStart(4, "0")}`;
}

function parseTimeInput(str) {
  const parts = str.split(":");
  if (parts.length === 2) {
    const m = parseInt(parts[0], 10) || 0;
    const s = parseFloat(parts[1]) || 0;
    return m * 60 + s;
  }
  return parseFloat(str) || 0;
}

export default function UnifiedClipEditor({ clip, onSave, onClose }) {
  const videoRef = useRef(null);

  const CONTEXT_SECONDS = 60;

  // A clip is one or more ranges of the source video. The trim controls below
  // edit whichever one is active; the panel above manages the set.
  const [segments, setSegments] = useState(() => segmentsOf(clip));
  const [activeIndex, setActiveIndex] = useState(0);
  const [segmentError, setSegmentError] = useState(null);
  const [videoDuration, setVideoDuration] = useState(null);

  const active = segments[activeIndex] ?? segments[0];
  const trimStart = active.start;
  const trimEnd = active.end;

  // The timeline below shows a window around the segment being trimmed, not
  // around the whole clip. For a clip of one segment those are the same thing,
  // which is the point - that view is unchanged. For a clip of several, a
  // window on the whole span would squash the piece you are editing down to a
  // sliver of a timeline that is mostly footage the clip does not contain.
  const contextStart = Math.max(0, trimStart - CONTEXT_SECONDS);
  // Clamped by the video's own length once that is known, so the window never
  // offers footage there is none of - the trim inputs accept anything up to
  // this edge, and a clip claiming time past the end renders shorter than it
  // says it is. Before the metadata loads there is nothing to clamp against.
  const contextEnd = Math.max(
    trimEnd,
    Math.min(videoDuration ?? Infinity, trimEnd + CONTEXT_SECONDS),
  );
  const contextDuration = contextEnd - contextStart;

  const setTrimStart = (value) =>
    setSegments((prev) => updateSegment(prev, activeIndex, { start: value }));
  const setTrimEnd = (value) =>
    setSegments((prev) => updateSegment(prev, activeIndex, { end: value }));

  // Video playback (absolute time in source video)
  const [currentTime, setCurrentTime] = useState(clip.start_time);

  // Words (absolute timestamps relative to source video)
  const [words, setWords] = useState([]);
  const [loadingWords, setLoadingWords] = useState(true);
  const [wordsError, setWordsError] = useState(null);

  // Word editing
  const [selectedWordIndex, setSelectedWordIndex] = useState(null);
  const [editedWordIndices, setEditedWordIndices] = useState(new Set());
  const [deletedWordCount, setDeletedWordCount] = useState(0);

  // Caption style
  const [captionStyle, setCaptionStyle] = useState(null); // Current style being edited
  const [originalCaptionStyle, setOriginalCaptionStyle] = useState(null); // Clip-specific style, if it has one
  // What the editor opened with, whether that came from the clip, from the job
  // or from the built-in default. Changes are measured against this, so a clip
  // with no style of its own does not count as edited the moment it opens.
  const [captionStyleBaseline, setCaptionStyleBaseline] = useState(null);
  const [captionStyleExpanded, setCaptionStyleExpanded] = useState(false);
  const [isLoadingStyle, setIsLoadingStyle] = useState(true);
  const [captionStyleSource, setCaptionStyleSource] = useState(null); // "clip" or "job"

  // UI state
  const [isApplying, setIsApplying] = useState(false);
  const [isSplitting, setIsSplitting] = useState(false);
  const [error, setError] = useState(null);
  const [sourceAvailable, setSourceAvailable] = useState(true);

  // Version naming
  const [versionName, setVersionName] = useState("");

  // Mobile detection
  const [isMobile, setIsMobile] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia('(max-width: 767px)');
    setIsMobile(mq.matches);
    const handler = (e) => setIsMobile(e.matches);
    mq.addEventListener('change', handler);
    return () => mq.removeEventListener('change', handler);
  }, []);

  // Bottom sheet state for mobile word editor
  const [wordSheetOpen, setWordSheetOpen] = useState(false);

  // Caption preview overlay
  const [showCaptions, setShowCaptions] = useState(false);

  const sourceVideoUrl = getSourceVideoUrl(clip.job_id);

  // Where the clip opens, fixed at mount. The video's `src` carries it as a
  // media fragment so the browser starts fetching there, and that must not
  // change as the user edits or the player reloads mid-edit.
  const openingMoment = useRef(segmentsOf(clip)[0].start).current;

  // Check source video availability (optional check, won't block editor)
  useEffect(() => {
    let cancelled = false;
    async function check() {
      try {
        // Use GET with range header to avoid downloading full video
        const res = await fetch(sourceVideoUrl, {
          method: "GET",
          headers: { "Range": "bytes=0-0" }
        });
        if (!cancelled && !res.ok && res.status !== 206) {
          setSourceAvailable(false);
        }
      } catch (err) {
        // If check fails, still allow editor to open - video player will show error if needed
        console.warn('Source video availability check failed:', err);
      }
    }
    check();
    return () => { cancelled = true; };
  }, [sourceVideoUrl]);

  // Load transcript and caption style on mount. The editor always opens on the
  // clip's latest saved state (DB boundaries + latest edited transcript +
  // latest caption style). Saved versions are export snapshots and do not
  // drive what the editor loads.
  useEffect(() => {
    console.log('🎬 UnifiedClipEditor mounted, clip.id:', clip.id, 'job_id:', clip.job_id);
    loadAll();
  }, [clip.id]);

  const loadAll = async () => {
    setLoadingWords(true);
    setIsLoadingStyle(true);
    setWordsError(null);

    // Step 1: load transcript words for the context window
    try {
      const jobData = await getTranscript(clip.job_id);
      const jobWords = jobData.segments?.flatMap((seg) => seg.words || []) || [];
      let allWords = jobWords;

      // Put the clip's edited words back in their places. The endpoint returns
      // the words inside the clip's segments, so those are the job words that
      // stand aside - not everything from the clip's first moment to its last,
      // which for a multi-segment clip would take the dialogue in the gaps with
      // it. Words the user deleted stay deleted either way. The clip's saved
      // segments are what the edited words were saved against, so unsaved
      // segment edits must not be consulted here.
      try {
        const clipData = await getClipTranscript(clip.id);
        allWords = spliceEditedWords(jobWords, clipData.words || [], segmentsOf(clip));
      } catch (clipErr) {
        // No clip-specific transcript, use full transcript as-is
      }

      // The whole transcript, not a window around the clip. The editor can now
      // add a piece from anywhere in the video, and a window around where the
      // clip happened to be when it opened would leave that piece with no words
      // at all - no captions for it after a save, and nothing to trim against.
      setWords(allWords);
    } catch (err) {
      console.error('❌ loadTranscript error:', err);
      setWordsError(err.message || "Failed to load transcript");
    } finally {
      setLoadingWords(false);
    }

    // Step 2: caption style (clip > job > default)
    try {
      const { style, source } = await getClipCaptionStyle(clip.id);
      setOriginalCaptionStyle(style);
      setCaptionStyleBaseline(style);
      setCaptionStyle(style);
      setCaptionStyleSource(source); // "clip" or "job"
    } catch (err) {
      const defaultStyle = {
        font_family: "auto",
        font_size: "medium",
        font_color: "#FFFFFF",
        outline_style: "both",
        position: "bottom",
        animation: "karaoke",
        background_color: "#000000",
        background_opacity: 0.8,
      };
      setOriginalCaptionStyle(null);
      setCaptionStyleBaseline(defaultStyle);
      setCaptionStyle(defaultStyle);
      setCaptionStyleSource(null);
    } finally {
      setIsLoadingStyle(false);
    }
  };

  // The words the clip says: those inside any of its segments, in the order it
  // plays them. For a single-segment clip that is the words between its two
  // boundaries, exactly as before.
  const activeWords = useMemo(
    () => wordsInSegments(words, segments),
    [words, segments],
  );

  // Context is what surrounds the segment being trimmed - the words a user can
  // pull into it by extending an edge. A word already in the clip is never
  // context, even when it sits beyond this segment's edges: another segment
  // further along the video is still part of the clip, and counting it twice
  // would draw it twice on the timeline.
  const inTheClip = useMemo(() => new Set(activeWords), [activeWords]);
  const contextWordsBefore = useMemo(() =>
    words.filter(w => w.end > contextStart && w.end <= trimStart && !inTheClip.has(w)),
    [words, contextStart, trimStart, inTheClip]
  );
  const contextWordsAfter = useMemo(() =>
    words.filter(w => w.start >= trimEnd && w.start < contextEnd && !inTheClip.has(w)),
    [words, trimEnd, contextEnd, inTheClip]
  );

  // The words the track below can actually draw. It covers the window around
  // the segment being trimmed, and a clip's other segments can sit anywhere in
  // the video, so their words have no position on it. They are still in the
  // clip - they are in `activeWords`, they are counted, they are captioned -
  // and the panel above is where the rest of the clip is shown.
  const visibleWords = useMemo(
    () =>
      wordsInWindow(
        [...contextWordsBefore, ...activeWords, ...contextWordsAfter],
        contextStart,
        contextEnd,
      ),
    [contextWordsBefore, activeWords, contextWordsAfter, contextStart, contextEnd]
  );

  // Derived state: current word (contains playhead)
  const currentWordIndex = useMemo(() => {
    return activeWords.findIndex(w => w.start <= currentTime && w.end >= currentTime);
  }, [activeWords, currentTime]);

  // Derived state: current caption chunk (mirrors backend chunk_size = 4 grouping in captioner.py)
  const currentCaptionChunk = useMemo(() => {
    if (!showCaptions || activeWords.length === 0) return null;
    const chunkSize = 4;
    for (let i = 0; i < activeWords.length; i += chunkSize) {
      const chunk = activeWords.slice(i, i + chunkSize);
      if (chunk.length === 0) continue;
      const chunkStart = chunk[0].start;
      const chunkEnd = chunk[chunk.length - 1].end;
      if (currentTime >= chunkStart && currentTime <= chunkEnd) return chunk;
    }
    return null;
  }, [activeWords, currentTime, showCaptions]);

  // Caption overlay position (anchor + offset from CaptionStyle)
  const captionOverlayPosition = useMemo(() => {
    const position = captionStyle?.position || "bottom";
    if (position === "top") return { top: "5%", left: "50%", transform: "translateX(-50%)" };
    if (position === "center") return { top: "50%", left: "50%", transform: "translate(-50%, -50%)" };
    if (position === "custom") {
      const px = captionStyle?.position_offset_px ?? 210;
      const pct = Math.max(0, Math.min(100, (px / 1920) * 100));
      return { bottom: `${pct}%`, left: "50%", transform: "translateX(-50%)" };
    }
    return { bottom: "11%", left: "50%", transform: "translateX(-50%)" };
  }, [captionStyle]);

  // Caption overlay text styling (approximates ASS rendering)
  const captionOverlayTextStyle = useMemo(() => {
    const fontSizeMap = { small: "0.95rem", medium: "1.2rem", large: "1.5rem" };
    const fontSize = fontSizeMap[captionStyle?.font_size] || "1.2rem";
    const outlineStyle = captionStyle?.outline_style || "both";
    let textShadow;
    if (outlineStyle === "outline" || outlineStyle === "both") {
      textShadow = "-2px -2px 0 #000, 2px -2px 0 #000, -2px 2px 0 #000, 2px 2px 0 #000";
    } else if (outlineStyle === "shadow") {
      textShadow = "2px 2px 4px rgba(0,0,0,0.9)";
    }
    let backgroundColor = "transparent";
    const bg = captionStyle?.background_color;
    const bgOpacity = captionStyle?.background_opacity ?? 0.8;
    if (bg && bg !== "#00000000" && bgOpacity > 0) {
      const hex = bg.replace("#", "");
      if (hex.length === 6) {
        const r = parseInt(hex.slice(0, 2), 16);
        const g = parseInt(hex.slice(2, 4), 16);
        const b = parseInt(hex.slice(4, 6), 16);
        backgroundColor = `rgba(${r}, ${g}, ${b}, ${bgOpacity})`;
      }
    }
    return {
      fontSize,
      color: captionStyle?.font_color || "#FFFFFF",
      fontFamily: captionStyle?.font_family && captionStyle.font_family !== "auto" ? captionStyle.font_family : undefined,
      textShadow,
      backgroundColor,
    };
  }, [captionStyle]);

  // Change detection
  const originalSegments = useMemo(() => segmentsOf(clip), [clip]);
  const boundariesChanged =
    JSON.stringify(segments) !== JSON.stringify(originalSegments);

  // The "extended / trimmed" note compares against what was saved. That only
  // reads as one thing for a clip of a single segment; once there are several,
  // an index no longer identifies the same piece across an add or a reorder,
  // and a note that guesses wrong is worse than no note.
  const savedActive =
    boundariesChanged && segments.length === 1 && originalSegments.length === 1
      ? originalSegments[0]
      : null;

  // Say why a save cannot go through before it is attempted, rather than
  // letting the backend refuse it after the fact.
  const saveBlockedReason = validationError(segments);
  const wordsChanged = editedWordIndices.size > 0 || deletedWordCount > 0;
  const captionStyleChanged =
    captionStyle !== null &&
    captionStyleBaseline !== null &&
    JSON.stringify(captionStyle) !== JSON.stringify(captionStyleBaseline);
  const hasChanges = boundariesChanged || wordsChanged || captionStyleChanged;

  // Preview plays the clip rather than the source: it steps from one segment
  // to the next in the order they are arranged, so the gaps between them are
  // never heard and a clip that opens on a later moment plays that way. How far
  // through it has got is not tracked - `nextPreviewStart` reads that off the
  // end it has just reached, so reordering mid-preview cannot strand it.
  const [isPreviewing, setIsPreviewing] = useState(false);

  // The end the video stopped at, for the note under it. Set when playback
  // stops at one and cleared the moment it starts again, because the note is
  // about a video sitting on a boundary.
  const [stoppedAt, setStoppedAt] = useState(null);

  const handleTimeUpdate = useCallback(() => {
    const video = videoRef.current;
    if (!video) return;
    setCurrentTime(video.currentTime);
  }, []);

  // Open on the clip's first moment rather than on the context window, and
  // record the video's length, which the segment strip spans.
  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    const onLoaded = () => {
      video.currentTime = openingMoment;
      if (Number.isFinite(video.duration)) setVideoDuration(video.duration);
    };
    video.addEventListener("loadedmetadata", onLoaded);
    return () => video.removeEventListener("loadedmetadata", onLoaded);
  }, [openingMoment]);

  // Playback stops when it reaches the end of a segment.
  //
  // The player holds the whole source video, so left alone it runs straight
  // through the clip's end and on into footage the clip does not contain, with
  // nothing on screen to mark the moment. Somebody setting the end point cannot
  // then tell whether the last word finishes inside the clip or just after it,
  // which is the one thing they are listening for. Pressing play again carries
  // on past the end, so what comes next is still there to hear.
  //
  // Checked once per animation frame, not only on the video's own timeupdate
  // event, which fires about four times a second. A quarter of a second of
  // audio from outside the clip is a syllable, and it is the syllable being
  // judged. Both drive the same check: frames are precise but stop arriving in
  // a hidden tab, timeupdate is coarse but never does.
  //
  // Which end to play straight through is decided from where the playhead is
  // each time playback starts, not remembered from the last stop. Sitting on an
  // end means "you have already seen this one", whoever put the playhead there
  // and whatever the segments have been edited into since.
  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;

    let frame = 0;
    let lastTime = video.currentTime;
    let playingOn = null;

    const check = () => {
      const previous = lastTime;
      lastTime = video.currentTime;

      // A seek is not playback, and the two are indistinguishable from the
      // playhead alone. Assigning currentTime moves it at once while the
      // `seeked` event arrives a task later, so a check landing in between
      // reads the jump as a stretch of playing - and a seek of less than a
      // second that happens to cross an end would be answered by pausing and
      // snapping back to it, undoing a seek the user deliberately made. The
      // `seeking` flag is set by the seek itself, synchronously, so it is true
      // for exactly that window.
      if (video.seeking) return;

      const end = endCrossed(segments, previous, lastTime, playingOn);
      if (end === null) return;

      const cutTo = isPreviewing ? nextPreviewStart(segments, end) : null;
      if (cutTo !== null) {
        video.currentTime = cutTo;
        setCurrentTime(cutTo);
        lastTime = cutTo;
        return;
      }
      if (isPreviewing) setIsPreviewing(false);

      video.pause();
      // Snap to the end exactly, so the frame left on screen is the clip's last
      // frame rather than one a few milliseconds past it. The playhead is
      // published here rather than left to the next timeupdate, because the
      // note about having stopped is worked out from it.
      video.currentTime = end;
      setCurrentTime(end);
      lastTime = end;
      setStoppedAt(end);
    };

    // Wherever the playhead has just landed, that is what "already seen" means
    // from here. Landing on an end plays through it, landing anywhere else
    // arms it - which covers resuming from a stop, the editor's own snap, and
    // the user dragging the scrubber, without having to tell them apart.
    const resync = () => {
      lastTime = video.currentTime;
      playingOn = endParkedAt(segments, lastTime);
    };

    const tick = () => {
      frame = requestAnimationFrame(tick);
      check();
    };

    const onPlay = () => {
      setStoppedAt(null);
      resync();
      // Never two loops at once: the effect starts one itself when it takes
      // over a video that is already playing, and the handle is what cleanup
      // has to cancel by.
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(tick);
    };
    const onStop = () => cancelAnimationFrame(frame);

    if (!video.paused) onPlay();
    video.addEventListener("play", onPlay);
    video.addEventListener("pause", onStop);
    video.addEventListener("ended", onStop);
    // Both edges of a seek: the flag is up from the first, and by the second
    // the playhead has settled on the frame it will actually show.
    video.addEventListener("seeking", resync);
    video.addEventListener("seeked", resync);
    // The video's own progress event, as well as the animation frames. A
    // hidden tab gets no frames but goes on playing, audibly, so without this
    // a clip backgrounded mid-play runs past its end and a preview runs
    // through the gaps into footage the clip does not contain. This fires
    // about four times a second whether the tab is visible or not, which is
    // coarse - hence the frames as well - but it is never absent.
    video.addEventListener("timeupdate", check);
    return () => {
      cancelAnimationFrame(frame);
      video.removeEventListener("play", onPlay);
      video.removeEventListener("pause", onStop);
      video.removeEventListener("ended", onStop);
      video.removeEventListener("seeking", resync);
      video.removeEventListener("seeked", resync);
      video.removeEventListener("timeupdate", check);
    };
  }, [segments, isPreviewing]);

  const handleSeek = useCallback(
    (absoluteTime) => {
      const video = videoRef.current;
      if (!video) return;
      video.currentTime = absoluteTime;
      setCurrentTime(absoluteTime);
    },
    [],
  );

  const handleWordClick = useCallback((wordIndex) => {
    const word = activeWords[wordIndex];
    if (!word) return;

    // Seek video to word start
    handleSeek(word.start);

    // Select word in sidebar
    setSelectedWordIndex(wordIndex);

    // Auto-open bottom sheet on mobile
    if (isMobile && !wordSheetOpen) {
      setWordSheetOpen(true);
    }
  }, [activeWords, handleSeek, isMobile, wordSheetOpen]);

  const handleWordEdit = useCallback((wordIndex, newText) => {
    const trimmed = newText.trim();
    if (!trimmed) return; // Deletion is routed through handleWordDelete

    // Find the actual index in the full words array
    const word = activeWords[wordIndex];
    const fullIndex = words.findIndex(w => w.start === word.start && w.end === word.end);

    if (fullIndex !== -1) {
      const newWords = [...words];
      newWords[fullIndex] = { ...newWords[fullIndex], text: trimmed };
      setWords(newWords);

      // Mark as edited
      setEditedWordIndices(prev => new Set(prev).add(fullIndex));
    }
  }, [activeWords, words]);

  const handleWordDelete = useCallback((wordIndex) => {
    const word = activeWords[wordIndex];
    if (!word) return;

    const fullIndex = words.findIndex(w => w.start === word.start && w.end === word.end);
    if (fullIndex === -1) return;

    // Remove from words array
    setWords(prev => prev.filter((_, i) => i !== fullIndex));

    // Clear selection if this word was selected
    setSelectedWordIndex(null);

    // Remap editedWordIndices: drop the deleted index, shift higher indices down by 1
    setEditedWordIndices(prev => {
      const next = new Set();
      prev.forEach(idx => {
        if (idx === fullIndex) return;
        next.add(idx > fullIndex ? idx - 1 : idx);
      });
      return next;
    });

    setDeletedWordCount(n => n + 1);
  }, [activeWords, words]);

  const handlePreview = () => {
    const video = videoRef.current;
    if (!video) return;
    if (isPreviewing) {
      video.pause();
      setIsPreviewing(false);
      return;
    }
    video.currentTime = segments[0].start;
    setCurrentTime(segments[0].start);
    setIsPreviewing(true);
    video.play();
  };

  const handleReset = () => {
    setEditedWordIndices(new Set());
    setDeletedWordCount(0);
    setError(null);
    setSegmentError(null);
    // Reload transcript and caption style from the clip's latest saved state,
    // and drop every unsaved segment edit, not only the first one's bounds.
    setSegments(segmentsOf(clip));
    setActiveIndex(0);
    loadAll();
  };

  // Split cuts the clip where the viewer is. The playhead is a source time, so
  // it has to be turned into a position on the rendered clip - which is what
  // the user is actually watching, and the only form that has one answer for a
  // clip whose pieces are not in source order.
  const splitOffset = sourceToClipTime(segments, currentTime);
  const splitRefusal = splitRefusalReason(segments, currentTime);

  const handleSplit = async () => {
    if (splitRefusal) {
      setError(splitRefusal);
      return;
    }
    if (!confirm(`Split this clip in two, ${formatTimeInput(splitOffset)} into the clip?`)) {
      return;
    }
    setIsSplitting(true);
    setError(null);
    try {
      await splitClip(clip.id, splitOffset);
      onSave();
    } catch (err) {
      setError(err.message || "Failed to split clip");
    } finally {
      setIsSplitting(false);
    }
  };

  // What gets stored as the clip's transcript: its own words, plus as much
  // either side as an edge can be dragged. The editor holds the whole video's
  // words so that a segment can be added from anywhere, but filing all of them
  // under one clip would put a copy of the job transcript beside every clip
  // anyone word-edited.
  const savedWords = useMemo(
    () => wordsWithinReach(words, segments, CONTEXT_SECONDS),
    [words, segments],
  );

  const handleSave = async () => {
    // Validate version name
    if (!versionName.trim()) {
      setError("Please enter a version name");
      return;
    }

    setIsApplying(true);
    setError(null);

    try {
      // Save caption style if changed (do this first, before regenerating captions)
      if (captionStyleChanged) {
        console.log('🎨 Saving caption style...');
        await saveClipCaptionStyle(clip.id, captionStyle);
        console.log('✅ Caption style saved');
      }

      // Case 1: Only boundaries changed
      if (boundariesChanged && !wordsChanged) {
        await trimClip(clip.id, segments);
      }
      // Case 2: Only words changed
      else if (wordsChanged && !boundariesChanged) {
        await editClipTranscript(clip.id, savedWords);
      }
      // Case 3: Both changed - sequential execution
      else if (boundariesChanged && wordsChanged) {
        // First trim (establishes new boundaries)
        await trimClip(clip.id, segments);
        // Then apply word edits within new boundaries
        await editClipTranscript(clip.id, savedWords);
      }

      // Generate versioned edit (both captioned and clean)
      console.log('🎬 Generating version:', versionName);
      await generateCaptionedEdit(clip.id, versionName);
      console.log('✅ Version created');

      // Clear version name for next edit
      setVersionName("");

      onSave();
    } catch (err) {
      if (err.message.includes("already exists")) {
        setError(`Version name "${versionName}" already exists. Please choose a different name.`);
      } else {
        setError(err.message || "Failed to save changes");
      }
      // Keep editor open, preserve unsaved changes
    } finally {
      setIsApplying(false);
    }
  };

  const handleStartInput = (e) => {
    const absoluteTime = parseTimeInput(e.target.value);
    // Allow extending backwards within context window
    if (absoluteTime >= contextStart && absoluteTime < trimEnd - 1) {
      setTrimStart(absoluteTime);
    }
  };

  const handleEndInput = (e) => {
    const absoluteTime = parseTimeInput(e.target.value);
    // Allow extending forwards within context window
    if (absoluteTime > trimStart + 1 && absoluteTime <= contextEnd) {
      setTrimEnd(absoluteTime);
    }
  };

  // Handle keyboard shortcuts
  useEffect(() => {
    const handleKeyDown = (e) => {
      if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA') return;

      if (e.key === ' ') {
        e.preventDefault();
        const video = videoRef.current;
        if (video) {
          if (video.paused) video.play();
          else video.pause();
        }
      } else if (e.key === 'ArrowLeft' && currentWordIndex > 0) {
        e.preventDefault();
        handleWordClick(currentWordIndex - 1);
      } else if (e.key === 'ArrowRight' && currentWordIndex < activeWords.length - 1) {
        e.preventDefault();
        handleWordClick(currentWordIndex + 1);
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [currentWordIndex, activeWords.length, handleWordClick]);

  const trimmedDuration = trimEnd - trimStart;
  const clipTotal = totalDuration(segments);

  // Which segment the video stopped at the end of. Asked of where the playhead
  // is now, so seeking away from the boundary or dragging it elsewhere takes
  // the note with it rather than leaving a sentence that is no longer true.
  const stoppedAtSegment = stoppedSegment(segments, stoppedAt, currentTime);

  return (
    <div className="bg-white border border-gray-200 rounded-lg p-4 mt-2">
      <div className="flex gap-4">
        {/* Main editor area */}
        <div className="flex-1">
          <div className="flex items-center justify-between mb-3">
            <div className="flex items-center gap-3">
              <h4 className="text-sm font-medium text-gray-700">Edit Clip</h4>
              {hasChanges && (
                <span className="text-xs bg-yellow-100 text-yellow-800 px-2 py-0.5 rounded">
                  Unsaved changes
                </span>
              )}
            </div>
            <button onClick={onClose} className="text-sm text-gray-400 hover:text-gray-600">Close</button>
          </div>

          {/* Video player */}
          <div className="relative bg-black rounded-lg overflow-hidden mb-2">
            <video
              ref={videoRef}
              src={`${sourceVideoUrl}#t=${openingMoment}`}
              controls
              preload="metadata"
              onTimeUpdate={handleTimeUpdate}
              onError={() => setSourceAvailable(false)}
              className="w-full max-h-80 object-contain"
            />
            {showCaptions && currentCaptionChunk && (
              <div
                className="absolute pointer-events-none px-3 py-1 rounded font-bold text-center"
                style={{ ...captionOverlayPosition, ...captionOverlayTextStyle }}
              >
                {currentCaptionChunk.map((w, i) => {
                  const isActive = currentTime >= w.start && currentTime <= w.end;
                  return (
                    <span
                      key={`${w.start}-${i}`}
                      style={{ color: isActive ? "#FFFF00" : captionOverlayTextStyle.color, marginRight: "0.3em" }}
                    >
                      {w.text}
                    </span>
                  );
                })}
              </div>
            )}
          </div>

          {/* Why the video stopped, and the caption preview toggle */}
          <div className="flex items-center justify-between gap-3 mb-3">
            <div className="text-xs text-gray-600 min-w-0">
              {stoppedAtSegment >= 0 && (
                <>
                  ⏸ Stopped at the end of{" "}
                  {segments.length > 1 ? `segment ${stoppedAtSegment + 1}` : "the clip"} -
                  press play to keep watching.
                </>
              )}
            </div>
            <button
              onClick={() => setShowCaptions((v) => !v)}
              className={`shrink-0 text-xs px-3 py-1 rounded-full transition-colors ${
                showCaptions ? "bg-blue-600 text-white" : "bg-gray-200 text-gray-700 hover:bg-gray-300"
              }`}
              title="Toggle live caption preview on the video"
            >
              {showCaptions ? "Hide Captions" : "Show Captions"}
            </button>
          </div>

          {/* Show warning if video fails to load */}
          {!sourceAvailable && (
            <div className="mb-3 p-2 bg-yellow-50 border border-yellow-200 rounded text-sm text-yellow-700">
              ⚠️ Source video couldn't load. The video may still be processing or unavailable. You can still edit the transcript.
            </div>
          )}

          {saveBlockedReason && (
            <p className="mb-2 text-xs text-red-600" role="alert">
              {saveBlockedReason}
            </p>
          )}

          <SegmentPanel
            segments={segments}
            activeIndex={activeIndex}
            videoDuration={videoDuration}
            currentTime={currentTime}
            error={segmentError}
            onSelect={(i) => {
              setActiveIndex(i);
              handleSeek(segments[i].start);
            }}
            onRemove={(i) => {
              const { segments: next, error } = removeSegment(segments, i);
              setSegments(next);
              setSegmentError(error);
              if (error) return;
              // Removing a piece earlier in the list shifts every later one down
              // by one, so holding the index would silently move the trim
              // controls onto a different piece than the one being edited.
              if (i < activeIndex) setActiveIndex(activeIndex - 1);
              else if (i === activeIndex) setActiveIndex(Math.min(i, next.length - 1));
            }}
            onMove={(i, direction) => {
              const next = moveSegment(segments, i, direction);
              if (next === segments) return; // already at the end of the list
              setSegments(next);
              if (i === activeIndex) setActiveIndex(i + direction);
              else if (i + direction === activeIndex) setActiveIndex(i);
            }}
            onAddHere={() => {
              const { segments: next, index, error } = addSegmentAt(segments, currentTime, {
                videoDuration,
              });
              setSegments(next);
              setSegmentError(error);
              if (!error) setActiveIndex(index);
            }}
            onSeek={handleSeek}
          />

          {segments.length > 1 && (
            <ClipTimeline
              segments={segments}
              currentTime={currentTime}
              onSeek={handleSeek}
            />
          )}

          {/* Thumbnail strip */}
          <div className="mb-3">
            <ThumbnailStrip
              jobId={clip.job_id}
              startTime={contextStart}
              endTime={contextEnd}
              trimStart={trimStart - contextStart}
              trimEnd={trimEnd - contextStart}
              count={12}
            />
          </div>

          {/* Word timeline + regular timeline */}
          <div className="mb-3">
            <WordTimeline
              duration={contextDuration}
              trimStart={trimStart - contextStart}
              trimEnd={trimEnd - contextStart}
              currentTime={currentTime - contextStart}
              onTrimStartChange={(relTime) => setTrimStart(contextStart + relTime)}
              onTrimEndChange={(relTime) => setTrimEnd(contextStart + relTime)}
              onSeek={(relTime) => handleSeek(contextStart + relTime)}
              words={visibleWords}
              activeWords={activeWords}
              absoluteStart={trimStart}
              absoluteEnd={trimEnd}
              currentWordIndex={currentWordIndex}
              editedWordIndices={editedWordIndices}
              onWordClick={handleWordClick}
              clipStartTime={contextStart}
              loadingWords={loadingWords}
              allWords={words}
            />
          </div>

          {/* Help text */}
          <div className="mb-2 text-xs text-gray-500 bg-blue-50 border border-blue-200 rounded p-2">
            💡 <strong>Tip:</strong> Drag the blue handles or edit the times below to adjust clip boundaries.
            You can extend the clip up to ±{CONTEXT_SECONDS}s beyond the current range.
          </div>

          {/* Caption Style Section */}
          <div className="mb-3">
            <button
              onClick={() => setCaptionStyleExpanded(!captionStyleExpanded)}
              className="w-full flex items-center justify-between p-2 bg-gray-50 hover:bg-gray-100 rounded text-sm text-gray-700 transition-colors"
              title="Customize font, colors, position, and animation for captions"
            >
              <div className="flex items-center gap-2">
                <span className="font-medium">Caption Style</span>
                {isLoadingStyle ? (
                  <span className="text-xs text-gray-400">Loading...</span>
                ) : captionStyleSource === "clip" ? (
                  <span className="text-xs bg-blue-100 text-blue-700 px-2 py-0.5 rounded">Customized</span>
                ) : (
                  <span className="text-xs bg-gray-200 text-gray-600 px-2 py-0.5 rounded">Using job default</span>
                )}
              </div>
              <span className="text-gray-400">{captionStyleExpanded ? "▼" : "▶"}</span>
            </button>

            {captionStyleExpanded && (
              <div className="mt-2 p-3 border border-gray-200 rounded-lg bg-white">
                {isLoadingStyle ? (
                  <div className="text-sm text-gray-500">Loading caption style...</div>
                ) : (
                  <>
                    <CaptionStyleEditor
                      style={captionStyle}
                      onChange={setCaptionStyle}
                      disabled={isApplying}
                    />
                    {captionStyleChanged && (
                      <div className="mt-2 text-xs text-blue-600">
                        Caption style will be applied when you save changes
                      </div>
                    )}
                    {!originalCaptionStyle && (
                      <div className="mt-2 text-xs text-gray-500">
                        Creating new caption style for this clip
                      </div>
                    )}
                  </>
                )}
              </div>
            )}
          </div>

          {/* Time inputs (absolute timestamps) */}
          <div className="flex items-center gap-4 mb-4 text-sm">
            <label className="flex items-center gap-1">
              <span className="text-gray-500">Start:</span>
              <input
                type="text"
                value={formatTimeInput(trimStart)}
                onChange={handleStartInput}
                className="w-24 text-sm font-mono bg-white border border-gray-300 rounded px-2 py-1 text-gray-900 focus:outline-none focus:border-blue-500"
              />
            </label>
            <label className="flex items-center gap-1">
              <span className="text-gray-500">End:</span>
              <input
                type="text"
                value={formatTimeInput(trimEnd)}
                onChange={handleEndInput}
                className="w-24 text-sm font-mono bg-white border border-gray-300 rounded px-2 py-1 text-gray-900 focus:outline-none focus:border-blue-500"
              />
            </label>
            <span className="text-gray-500">
              {segments.length > 1 ? "This segment" : "Duration"}:{" "}
              <span className="font-mono">{formatTimeInput(trimmedDuration)}</span>
            </span>
            {segments.length > 1 && (
              <span className="text-gray-700">
                Clip total:{" "}
                <span className="font-mono">{formatTimeInput(clipTotal)}</span>
              </span>
            )}
            {savedActive && (
              <span className="text-xs text-blue-600">
                {trimStart < savedActive.start ? '← Extended' : trimStart > savedActive.start ? '→ Trimmed' : ''}
                {trimEnd > savedActive.end ? ' Extended →' : trimEnd < savedActive.end ? ' Trimmed ←' : ''}
              </span>
            )}
          </div>

          {/* Warnings */}
          {wordsError && (
            <div className="mb-3 p-2 bg-yellow-50 border border-yellow-200 rounded text-sm text-yellow-700">
              {wordsError}
            </div>
          )}
          {activeWords.length === 0 && words.length > 0 && (
            <div className="mb-3 p-2 bg-yellow-50 border border-yellow-200 rounded text-sm text-yellow-700">
              No words in selected range. Adjust clip boundaries to include words.
            </div>
          )}
          {error && (
            <div className="mb-3 p-2 bg-red-50 border border-red-200 rounded text-sm text-red-700">
              {error}
            </div>
          )}

          {/* Version name input */}
          <div className="mb-4">
            <label className="block text-sm text-gray-700 mb-1">
              Version Name <span className="text-red-500">*</span>
            </label>
            <input
              type="text"
              value={versionName}
              onChange={(e) => setVersionName(e.target.value)}
              placeholder="e.g., Shorter cut, Blue captions, Final version"
              className="w-full text-sm bg-white border border-gray-300 rounded px-3 py-2 text-gray-900 focus:outline-none focus:border-blue-500"
              maxLength={50}
            />
            <p className="text-xs text-gray-500 mt-1">
              Give this version a unique name to identify it later. Both captioned and clean versions will be created.
            </p>
          </div>

          {/* Action buttons */}
          <div className="flex items-center gap-3">
            <button
              onClick={() => handleSeek(segments[0].start)}
              className="text-sm text-blue-600 hover:text-blue-700"
              title="Jump to where the clip opens"
            >
              ⏮ Go to Start
            </button>
            <button
              onClick={handlePreview}
              className="text-sm text-blue-600 hover:text-blue-700"
              title="Play the clip as it will render, skipping the gaps between segments"
            >
              {isPreviewing ? "⏸ Stop Preview" : "▶ Preview Clip"}
            </button>
            <button
              onClick={handleSplit}
              disabled={isSplitting || hasChanges || Boolean(splitRefusal)}
              className="text-sm text-blue-600 hover:text-blue-700 disabled:opacity-30 disabled:hover:text-blue-600"
              title={
                hasChanges
                  ? "Save or reset your changes before splitting"
                  : splitRefusal || "Cut this clip in two where the playhead is"
              }
            >
              {isSplitting ? "Splitting..." : "✂ Split Here"}
            </button>
            <button
              onClick={handleReset}
              disabled={!hasChanges}
              className="text-sm text-gray-500 hover:text-gray-700 disabled:opacity-30"
              title="Discard all unsaved changes"
            >
              Reset
            </button>
            <button
              onClick={handleSave}
              disabled={isApplying || !hasChanges || !versionName.trim() || Boolean(saveBlockedReason)}
              className="bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white text-sm font-medium px-4 py-2 rounded-lg transition-colors"
              title="Save changes and create both captioned and clean versions"
            >
              {isApplying ? "Saving..." : "Save Changes"}
            </button>
          </div>

          {/* Mobile: Edit Words button */}
          {isMobile && (
            <button
              onClick={() => setWordSheetOpen(true)}
              className="mt-3 w-full py-2.5 bg-gray-100 hover:bg-gray-200 text-sm font-medium text-gray-700 rounded-lg transition-colors"
            >
              Edit Words ({activeWords.length})
            </button>
          )}
        </div>

        {/* Desktop: Word editor sidebar */}
        {!isMobile && (
          <WordEditorSidebar
            words={activeWords}
            selectedWordIndex={selectedWordIndex}
            currentWordIndex={currentWordIndex}
            editedWordIndices={editedWordIndices}
            onSelectWord={handleWordClick}
            onEditWord={handleWordEdit}
            onDeleteWord={handleWordDelete}
            loadingWords={loadingWords}
            allWords={words}
          />
        )}
      </div>

      {/* Mobile: Word editor bottom sheet */}
      {isMobile && (
        <BottomSheet
          isOpen={wordSheetOpen}
          onClose={() => setWordSheetOpen(false)}
          title={`Word Editor (${activeWords.length} words)`}
        >
          <WordEditorSidebar
            embedded
            words={activeWords}
            selectedWordIndex={selectedWordIndex}
            currentWordIndex={currentWordIndex}
            editedWordIndices={editedWordIndices}
            onSelectWord={handleWordClick}
            onEditWord={handleWordEdit}
            onDeleteWord={handleWordDelete}
            loadingWords={loadingWords}
            allWords={words}
          />
        </BottomSheet>
      )}
    </div>
  );
}

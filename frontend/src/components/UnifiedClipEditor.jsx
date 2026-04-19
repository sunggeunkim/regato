import { useState, useRef, useCallback, useEffect, useMemo } from "react";
import Timeline from "./Timeline";
import ThumbnailStrip from "./ThumbnailStrip";
import WordTimeline from "./WordTimeline";
import WordEditorSidebar from "./WordEditorSidebar";
import BottomSheet from "./BottomSheet";
import CaptionStyleEditor from "./CaptionStyleEditor";
import { trimClip, editClipTranscript, getSourceVideoUrl, getClipTranscript, getTranscript, generateCaptionedEdit, getClipCaptionStyle, saveClipCaptionStyle } from "../api";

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

  // Context window: show ±60s around the clip (or until video boundaries)
  const CONTEXT_SECONDS = 60;
  const contextStart = Math.max(0, clip.start_time - CONTEXT_SECONDS);
  const contextEnd = clip.end_time + CONTEXT_SECONDS; // Will be clamped by video duration
  const contextDuration = contextEnd - contextStart;

  // Clip boundaries (absolute timestamps in source video)
  const [trimStart, setTrimStart] = useState(clip.start_time);
  const [trimEnd, setTrimEnd] = useState(clip.end_time);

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
  const [originalCaptionStyle, setOriginalCaptionStyle] = useState(null); // Original style loaded
  const [captionStyleExpanded, setCaptionStyleExpanded] = useState(false);
  const [isLoadingStyle, setIsLoadingStyle] = useState(true);
  const [captionStyleSource, setCaptionStyleSource] = useState(null); // "clip" or "job"

  // UI state
  const [isApplying, setIsApplying] = useState(false);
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

  const clipDuration = clip.duration;
  const sourceVideoUrl = getSourceVideoUrl(clip.job_id);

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

  // Load transcript and caption style on mount
  useEffect(() => {
    console.log('🎬 UnifiedClipEditor mounted, clip.id:', clip.id, 'job_id:', clip.job_id);
    loadTranscript();
    loadCaptionStyle();
  }, [clip.id]);

  const loadTranscript = async () => {
    console.log('🔄 loadTranscript called for clip:', clip.id, 'job:', clip.job_id);
    setLoadingWords(true);
    setWordsError(null);
    try {
      // Always load full job transcript for context window
      console.log('📝 Loading full job transcript for job:', clip.job_id);
      const jobData = await getTranscript(clip.job_id);

      // Extract all words from all segments
      let allWords = jobData.segments?.flatMap(seg => seg.words || []) || [];
      console.log('📝 Full job transcript loaded:', allWords.length, 'total words');

      // Try loading clip-specific transcript to overlay any edits
      try {
        console.log('📝 Checking for clip-specific transcript edits...');
        const clipData = await getClipTranscript(clip.id);
        const editedWords = clipData.words || [];
        console.log('📝 Found clip-specific edits:', editedWords.length, 'words');

        // Merge edited words into full transcript by matching timestamps
        if (editedWords.length > 0) {
          const editedMap = new Map(
            editedWords.map(w => [`${w.start}-${w.end}`, w])
          );
          allWords = allWords.map(w => {
            const key = `${w.start}-${w.end}`;
            return editedMap.has(key) ? editedMap.get(key) : w;
          });
          console.log('📝 Merged edits into full transcript');
        }
      } catch (clipErr) {
        // No clip-specific transcript, use full transcript as-is
        console.log('📝 No clip-specific edits (expected):', clipErr.message);
      }

      // Filter words to context window (±30s around clip)
      const contextWords = allWords.filter(w =>
        w.end >= contextStart && w.start <= contextEnd
      );

      console.log('📝 Context window:', contextStart, '-', contextEnd);
      console.log('📝 Words in context:', contextWords.length);
      console.log('📝 Clip boundaries:', clip.start_time, '-', clip.end_time);

      // Debug: Check first few words structure
      if (contextWords.length > 0) {
        console.log('📝 First 3 context words:', contextWords.slice(0, 3).map(w => ({
          text: w.text,
          start: w.start,
          end: w.end,
          hasText: !!w.text,
          textType: typeof w.text,
          textLength: w.text?.length
        })));
      }

      console.log('✅ Setting words state with', contextWords.length, 'words');
      setWords(contextWords);
    } catch (err) {
      console.error('❌ loadTranscript error:', err);
      setWordsError(err.message || "Failed to load transcript");
    } finally {
      console.log('🏁 loadTranscript finished, loadingWords=false');
      setLoadingWords(false);
    }
  };

  const loadCaptionStyle = async () => {
    console.log('🎨 Loading caption style for clip:', clip.id);
    setIsLoadingStyle(true);
    try {
      // API returns { style, source }
      const { style, source } = await getClipCaptionStyle(clip.id);
      console.log('🎨 Loaded caption style:', style, 'source:', source);

      // Store both original and current for change detection
      setOriginalCaptionStyle(style);
      setCaptionStyle(style);
      setCaptionStyleSource(source); // "clip" or "job"
    } catch (err) {
      // No caption style configured - initialize with default
      console.log('🎨 No caption style found, initializing with default:', err.message);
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
      setOriginalCaptionStyle(null); // No original style
      setCaptionStyle(defaultStyle); // Allow editing from default
      setCaptionStyleSource(null);
    } finally {
      setIsLoadingStyle(false);
    }
  };

  // Derived state: active words (within current clip boundaries)
  const activeWords = useMemo(() => {
    const active = words.filter(w => w.end > trimStart && w.start < trimEnd);
    console.log('🎯 Active words updated:', active.length, 'words between', trimStart, '-', trimEnd);
    if (active.length > 0) {
      console.log('🎯 First active word:', {
        text: active[0].text,
        start: active[0].start,
        end: active[0].end,
        fullObject: active[0]
      });
    }
    return active;
  }, [words, trimStart, trimEnd]);

  // Derived state: context words (all words in the context window)
  const contextWordsBefore = useMemo(() =>
    words.filter(w => w.end > contextStart && w.end <= trimStart),
    [words, contextStart, trimStart]
  );
  const contextWordsAfter = useMemo(() =>
    words.filter(w => w.start >= trimEnd && w.start < contextEnd),
    [words, trimEnd, contextEnd]
  );

  // Derived state: all visible words (active + context)
  const visibleWords = useMemo(() =>
    [...contextWordsBefore, ...activeWords, ...contextWordsAfter],
    [contextWordsBefore, activeWords, contextWordsAfter]
  );

  // Derived state: current word (contains playhead)
  const currentWordIndex = useMemo(() => {
    return activeWords.findIndex(w => w.start <= currentTime && w.end >= currentTime);
  }, [activeWords, currentTime]);

  // Change detection
  const boundariesChanged = trimStart !== clip.start_time || trimEnd !== clip.end_time;
  const wordsChanged = editedWordIndices.size > 0 || deletedWordCount > 0;
  const captionStyleChanged = captionStyle !== null && (
    originalCaptionStyle === null || // New style being created
    JSON.stringify(captionStyle) !== JSON.stringify(originalCaptionStyle)
  );
  const hasChanges = boundariesChanged || wordsChanged || captionStyleChanged;

  // Video event handlers
  const handleTimeUpdate = useCallback(() => {
    const video = videoRef.current;
    if (!video) return;
    setCurrentTime(video.currentTime);
  }, []);


  // Set initial video time to clip start (not context start)
  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    const onLoaded = () => {
      video.currentTime = clip.start_time; // Start from clip beginning, not context window
    };
    video.addEventListener("loadedmetadata", onLoaded);
    return () => video.removeEventListener("loadedmetadata", onLoaded);
  }, [clip.start_time]);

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
    video.currentTime = trimStart;
    video.play();
  };

  const handleReset = () => {
    setTrimStart(clip.start_time);
    setTrimEnd(clip.end_time);
    setEditedWordIndices(new Set());
    setDeletedWordCount(0);
    // Reset caption style to original
    setCaptionStyle(originalCaptionStyle);
    setError(null);
    loadTranscript(); // Reload original transcript
  };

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
        await trimClip(clip.id, trimStart, trimEnd);
      }
      // Case 2: Only words changed
      else if (wordsChanged && !boundariesChanged) {
        await editClipTranscript(clip.id, words);
      }
      // Case 3: Both changed - sequential execution
      else if (boundariesChanged && wordsChanged) {
        // First trim (establishes new boundaries)
        await trimClip(clip.id, trimStart, trimEnd);
        // Then apply word edits within new boundaries
        await editClipTranscript(clip.id, words);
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
          <div className="bg-black rounded-lg overflow-hidden mb-3">
            <video
              ref={videoRef}
              src={`${sourceVideoUrl}#t=${contextStart}`}
              controls
              preload="metadata"
              onTimeUpdate={handleTimeUpdate}
              onError={() => setSourceAvailable(false)}
              className="w-full max-h-80 object-contain"
            />
          </div>

          {/* Show warning if video fails to load */}
          {!sourceAvailable && (
            <div className="mb-3 p-2 bg-yellow-50 border border-yellow-200 rounded text-sm text-yellow-700">
              ⚠️ Source video couldn't load. The video may still be processing or unavailable. You can still edit the transcript.
            </div>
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
              Duration: <span className="font-mono">{formatTimeInput(trimmedDuration)}</span>
            </span>
            {boundariesChanged && (
              <span className="text-xs text-blue-600">
                {trimStart < clip.start_time ? '← Extended' : trimStart > clip.start_time ? '→ Trimmed' : ''}
                {trimEnd > clip.end_time ? ' Extended →' : trimEnd < clip.end_time ? ' Trimmed ←' : ''}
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
              onClick={() => handleSeek(trimStart)}
              className="text-sm text-blue-600 hover:text-blue-700"
              title="Jump to clip start"
            >
              ⏮ Go to Start
            </button>
            <button
              onClick={handlePreview}
              className="text-sm text-blue-600 hover:text-blue-700"
              title="Preview your changes in the video player"
            >
              Preview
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
              disabled={isApplying || !hasChanges || !versionName.trim()}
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

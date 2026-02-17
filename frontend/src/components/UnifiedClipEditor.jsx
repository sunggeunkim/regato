import { useState, useRef, useCallback, useEffect, useMemo } from "react";
import Timeline from "./Timeline";
import ThumbnailStrip from "./ThumbnailStrip";
import WordTimeline from "./WordTimeline";
import WordEditorSidebar from "./WordEditorSidebar";
import { trimClip, editClipTranscript, getSourceVideoUrl, getClipTranscript, getTranscript } from "../api";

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

  // Context window: show ±30s around the clip (or until video boundaries)
  const CONTEXT_SECONDS = 30;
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

  // UI state
  const [isApplying, setIsApplying] = useState(false);
  const [error, setError] = useState(null);
  const [sourceAvailable, setSourceAvailable] = useState(true);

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

  // Load transcript on mount
  useEffect(() => {
    loadTranscript();
  }, [clip.id]);

  const loadTranscript = async () => {
    setLoadingWords(true);
    setWordsError(null);
    try {
      // Try loading clip-specific transcript first (if user has edited it)
      let allWords = [];
      try {
        const clipData = await getClipTranscript(clip.id);
        allWords = clipData.words || [];
        console.log('📝 Loaded clip-specific transcript:', allWords.length, 'words');
      } catch {
        // If clip transcript doesn't exist, load full job transcript
        console.log('📝 Loading full job transcript for job:', clip.job_id);
        const jobData = await getTranscript(clip.job_id);
        // Extract all words from all segments
        allWords = jobData.segments?.flatMap(seg => seg.words || []) || [];
        console.log('📝 Full job transcript loaded:', allWords.length, 'total words');
      }

      // Filter words to context window (±30s around clip)
      const contextWords = allWords.filter(w =>
        w.end >= contextStart && w.start <= contextEnd
      );

      console.log('📝 Context window:', contextStart, '-', contextEnd);
      console.log('📝 Words in context:', contextWords.length);
      console.log('📝 Clip boundaries:', clip.start_time, '-', clip.end_time);

      setWords(contextWords);
    } catch (err) {
      setWordsError(err.message || "Failed to load transcript");
      console.error('Failed to load transcript:', err);
    } finally {
      setLoadingWords(false);
    }
  };

  // Derived state: active words (within current clip boundaries)
  const activeWords = useMemo(() => {
    const active = words.filter(w => w.end > trimStart && w.start < trimEnd);
    console.log('🎯 Active words updated:', active.length, 'words between', trimStart, '-', trimEnd);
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
  const wordsChanged = editedWordIndices.size > 0;
  const hasChanges = boundariesChanged || wordsChanged;

  // Video event handlers
  const handleTimeUpdate = useCallback(() => {
    const video = videoRef.current;
    if (!video) return;
    setCurrentTime(video.currentTime);
  }, []);

  // Auto-stop playback at trimEnd
  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    const onUpdate = () => {
      if (video.currentTime > trimEnd) {
        video.pause();
        video.currentTime = trimEnd;
      }
    };
    video.addEventListener("timeupdate", onUpdate);
    return () => video.removeEventListener("timeupdate", onUpdate);
  }, [trimEnd]);

  // Set initial video time to context start
  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    const onLoaded = () => {
      video.currentTime = contextStart;
    };
    video.addEventListener("loadedmetadata", onLoaded);
    return () => video.removeEventListener("loadedmetadata", onLoaded);
  }, [contextStart]);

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
  }, [activeWords, handleSeek]);

  const handleWordEdit = useCallback((wordIndex, newText) => {
    if (!newText.trim()) return; // Validate non-empty

    // Find the actual index in the full words array
    const word = activeWords[wordIndex];
    const fullIndex = words.findIndex(w => w.start === word.start && w.end === word.end);

    if (fullIndex !== -1) {
      const newWords = [...words];
      newWords[fullIndex] = { ...newWords[fullIndex], text: newText };
      setWords(newWords);

      // Mark as edited
      setEditedWordIndices(prev => new Set(prev).add(fullIndex));
    }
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
    setError(null);
    loadTranscript(); // Reload original transcript
  };

  const handleSave = async () => {
    setIsApplying(true);
    setError(null);

    try {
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

      onSave();
    } catch (err) {
      setError(err.message || "Failed to save changes");
      // Keep editor open, preserve unsaved changes
    } finally {
      setIsApplying(false);
    }
  };

  const handleStartInput = (e) => {
    const val = parseTimeInput(e.target.value);
    const absoluteTime = contextStart + val;
    // Allow extending backwards within context window
    if (absoluteTime >= contextStart && absoluteTime < trimEnd - 1) {
      setTrimStart(absoluteTime);
    }
  };

  const handleEndInput = (e) => {
    const val = parseTimeInput(e.target.value);
    const absoluteTime = contextStart + val;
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

          {/* Time inputs */}
          <div className="flex items-center gap-4 mb-4 text-sm">
            <label className="flex items-center gap-1">
              <span className="text-gray-500">Start:</span>
              <input
                type="text"
                value={formatTimeInput(trimStart - contextStart)}
                onChange={handleStartInput}
                className="w-24 text-sm font-mono bg-white border border-gray-300 rounded px-2 py-1 text-gray-900 focus:outline-none focus:border-blue-500"
              />
            </label>
            <label className="flex items-center gap-1">
              <span className="text-gray-500">End:</span>
              <input
                type="text"
                value={formatTimeInput(trimEnd - contextStart)}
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

          {/* Action buttons */}
          <div className="flex items-center gap-3">
            <button
              onClick={handlePreview}
              className="text-sm text-blue-600 hover:text-blue-700"
            >
              Preview
            </button>
            <button
              onClick={handleReset}
              disabled={!hasChanges}
              className="text-sm text-gray-500 hover:text-gray-700 disabled:opacity-30"
            >
              Reset
            </button>
            <button
              onClick={handleSave}
              disabled={isApplying || !hasChanges}
              className="bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white text-sm font-medium px-4 py-2 rounded-lg transition-colors"
            >
              {isApplying ? "Saving..." : "Save Changes"}
            </button>
          </div>
        </div>

        {/* Word editor sidebar */}
        <WordEditorSidebar
          words={activeWords}
          selectedWordIndex={selectedWordIndex}
          editedWordIndices={editedWordIndices}
          onSelectWord={setSelectedWordIndex}
          onEditWord={handleWordEdit}
          loadingWords={loadingWords}
          allWords={words}
        />
      </div>
    </div>
  );
}

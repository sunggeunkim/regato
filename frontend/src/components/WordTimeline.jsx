import Timeline from "./Timeline";
import WordTrack from "./WordTrack";

export default function WordTimeline({
  duration,
  trimStart,
  trimEnd,
  currentTime,
  onTrimStartChange,
  onTrimEndChange,
  onSeek,
  words,
  activeWords,
  absoluteStart,
  absoluteEnd,
  currentWordIndex,
  editedWordIndices,
  onWordClick,
  onWordDoubleClick,
  clipStartTime,
  loadingWords,
  allWords,
  inlineEditingWordIndex,
  inlineEditText,
  onInlineEditTextChange,
  onInlineEditSave,
  onInlineEditCancel,
}) {
  return (
    <div className="w-full">
      {/* Word track visualization */}
      {loadingWords ? (
        <div className="h-8 mb-1 bg-gray-100 rounded animate-pulse flex items-center justify-center">
          <span className="text-xs text-gray-400">Loading words...</span>
        </div>
      ) : (
        <WordTrack
          words={words}
          activeWords={activeWords}
          absoluteStart={absoluteStart}
          absoluteEnd={absoluteEnd}
          currentWordIndex={currentWordIndex}
          editedWordIndices={editedWordIndices}
          onWordClick={onWordClick}
          onWordDoubleClick={onWordDoubleClick}
          clipStartTime={clipStartTime}
          duration={duration}
          allWords={allWords}
          inlineEditingWordIndex={inlineEditingWordIndex}
          inlineEditText={inlineEditText}
          onInlineEditTextChange={onInlineEditTextChange}
          onInlineEditSave={onInlineEditSave}
          onInlineEditCancel={onInlineEditCancel}
        />
      )}

      {/* Regular timeline with trim handles */}
      <Timeline
        duration={duration}
        trimStart={trimStart}
        trimEnd={trimEnd}
        currentTime={currentTime}
        onTrimStartChange={onTrimStartChange}
        onTrimEndChange={onTrimEndChange}
        onSeek={onSeek}
      />

      {/* Help text */}
      <div className="mt-2 text-xs text-gray-500">
        <div className="flex items-center gap-4 flex-wrap">
          <div className="flex items-center gap-1">
            <div className="w-3 h-3 bg-green-500 rounded"></div>
            <span>Active words</span>
          </div>
          <div className="flex items-center gap-1">
            <div className="w-3 h-3 bg-gray-300 opacity-40 rounded"></div>
            <span>Excluded words</span>
          </div>
          <div className="flex items-center gap-1">
            <div className="w-3 h-3 bg-yellow-400 rounded"></div>
            <span>Current word</span>
          </div>
          <div className="flex items-center gap-1">
            <div className="w-3 h-3 bg-blue-500 rounded"></div>
            <span>Edited word</span>
          </div>
          <span className="text-gray-400">|</span>
          <span>Click words to select • Double-click to edit • Spacebar to play/pause • Arrows to navigate</span>
        </div>
      </div>
    </div>
  );
}

import { useMemo } from "react";

export default function WordTrack({
  words,
  activeWords,
  absoluteStart,
  absoluteEnd,
  currentWordIndex,
  editedWordIndices,
  onWordClick,
  onWordDoubleClick,
  clipStartTime,
  duration,
  allWords, // Full words array to check edited status
  inlineEditingWordIndex,
  inlineEditText,
  onInlineEditTextChange,
  onInlineEditSave,
  onInlineEditCancel,
}) {
  // Convert words to positioned blocks
  const wordBlocks = useMemo(() => {
    return words.map((word, idx) => {
      // Position calculation (fraction-based relative to clip duration and start)
      // Words have absolute timestamps, need to convert to relative positions
      const relativeStart = word.start - clipStartTime;
      const relativeEnd = word.end - clipStartTime;

      const left = (relativeStart / duration) * 100;
      const width = ((relativeEnd - relativeStart) / duration) * 100;

      // Determine if this word is active (within boundaries)
      const isActive = word.end > absoluteStart && word.start < absoluteEnd;

      // Find the active word index for this word (if it's active)
      let activeWordIdx = -1;
      if (isActive) {
        activeWordIdx = activeWords.findIndex(w =>
          w.start === word.start && w.end === word.end && w.text === word.text
        );
      }

      // Find if this word is the current one (under playhead)
      const isCurrent = activeWordIdx === currentWordIndex;

      // Check if word is edited - we check if any index in editedWordIndices
      // corresponds to a word with matching timestamps in allWords
      const isEdited = allWords && Array.from(editedWordIndices).some(editedIdx => {
        const editedWord = allWords[editedIdx];
        return editedWord &&
               editedWord.start === word.start &&
               editedWord.end === word.end;
      });

      // Color coding
      const bgColor = isCurrent
        ? 'bg-yellow-400'
        : isActive
          ? (isEdited ? 'bg-blue-500' : 'bg-green-500')
          : 'bg-gray-300 opacity-40';

      return {
        word,
        left,
        width,
        bgColor,
        isActive,
        isCurrent,
        activeWordIdx,
        index: idx,
      };
    });
  }, [words, clipStartTime, duration, absoluteStart, absoluteEnd, activeWords, currentWordIndex, editedWordIndices, allWords]);

  return (
    <div className="relative w-full h-8 mb-1">
      {wordBlocks.map(({ word, left, width, bgColor, isActive, activeWordIdx, index }) => {
        const isEditing = inlineEditingWordIndex === activeWordIdx;

        return (
          <div
            key={`${word.start}-${word.end}-${index}`}
            className={`absolute h-6 ${bgColor} rounded ${isActive ? 'cursor-pointer hover:opacity-80' : 'cursor-default'} transition-opacity`}
            style={{
              left: `${Math.max(0, left)}%`,
              width: `${Math.max(0.5, width)}%`,
              top: '4px',
              zIndex: isEditing ? 50 : 1,
            }}
            onClick={() => isActive && activeWordIdx >= 0 && !isEditing && onWordClick(activeWordIdx)}
            onDoubleClick={() => isActive && activeWordIdx >= 0 && onWordDoubleClick && onWordDoubleClick(activeWordIdx)}
            title={isEditing ? undefined : `${word.text} (${word.start.toFixed(1)}s - ${word.end.toFixed(1)}s)`}
          >
            {/* Inline editing mode */}
            {isEditing ? (
              <input
                type="text"
                value={inlineEditText}
                onChange={(e) => onInlineEditTextChange(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    onInlineEditSave();
                  } else if (e.key === 'Escape') {
                    e.preventDefault();
                    onInlineEditCancel();
                  }
                }}
                onBlur={onInlineEditSave}
                autoFocus
                className="absolute inset-0 w-full h-full text-[10px] px-1 bg-white text-gray-900 border-2 border-blue-500 rounded focus:outline-none"
                style={{ minWidth: '80px' }}
              />
            ) : (
              /* Show word text for wider blocks */
              width > 3 && (
                <span className="text-[8px] text-white font-medium px-0.5 truncate block">
                  {word.text}
                </span>
              )
            )}
          </div>
        );
      })}
      {words.length === 0 && (
        <div className="absolute inset-0 flex items-center justify-center">
          <span className="text-xs text-gray-400">No words available</span>
        </div>
      )}
    </div>
  );
}

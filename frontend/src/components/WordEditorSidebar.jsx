import { useState, useEffect, useRef } from "react";

export default function WordEditorSidebar({
  words,
  selectedWordIndex,
  currentWordIndex,
  editedWordIndices,
  onSelectWord,
  onEditWord,
  onDeleteWord,
  loadingWords,
  allWords,
  embedded = false,
}) {
  const [editingText, setEditingText] = useState("");
  const selectedRef = useRef(null);
  const currentRef = useRef(null);

  // Debug: Log when words prop changes
  useEffect(() => {
    console.log('📋 WordEditorSidebar received:', words.length, 'words');
    if (words.length > 0) {
      console.log('📋 First word:', words[0].text, 'at', words[0].start);
      console.log('📋 Last word:', words[words.length - 1].text, 'at', words[words.length - 1].start);
    }
  }, [words]);

  // Update editing text when selection changes
  useEffect(() => {
    if (selectedWordIndex !== null && words[selectedWordIndex]) {
      setEditingText(words[selectedWordIndex].text);
    }
  }, [selectedWordIndex, words]);

  // Auto-scroll to selected word
  useEffect(() => {
    if (selectedRef.current) {
      selectedRef.current.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  }, [selectedWordIndex]);

  // Auto-scroll to current word (as video plays)
  useEffect(() => {
    if (currentRef.current && currentWordIndex !== selectedWordIndex) {
      // Only auto-scroll current word if it's different from selected
      // This prevents fighting between user selection and playback
      currentRef.current.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  }, [currentWordIndex, selectedWordIndex]);

  const handleSaveWord = () => {
    if (selectedWordIndex === null) return;
    const trimmed = editingText.trim();
    if (!trimmed) {
      // Empty text = delete the word row
      onDeleteWord?.(selectedWordIndex);
      return;
    }
    const originalText = words[selectedWordIndex]?.text;
    if (trimmed !== originalText) {
      onEditWord(selectedWordIndex, trimmed);
    }
  };

  const handleBlur = () => {
    handleSaveWord();
    onSelectWord(null);
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSaveWord();
      onSelectWord(null);
    } else if (e.key === 'Escape') {
      e.preventDefault();
      setEditingText(words[selectedWordIndex]?.text || '');
      onSelectWord(null);
    }
  };

  if (loadingWords) {
    return (
      <div className={embedded ? "flex-1" : "w-80 flex-shrink-0 border-l border-gray-200 pl-4"}>
        <h5 className="text-sm font-medium text-gray-700 mb-3">Word Editor</h5>
        <div className="space-y-2">
          {[1, 2, 3, 4, 5].map(i => (
            <div key={i} className="h-10 bg-gray-100 rounded animate-pulse"></div>
          ))}
        </div>
      </div>
    );
  }

  if (words.length === 0) {
    return (
      <div className={embedded ? "flex-1" : "w-80 flex-shrink-0 border-l border-gray-200 pl-4"}>
        <h5 className="text-sm font-medium text-gray-700 mb-3">Word Editor</h5>
        <p className="text-sm text-gray-500">No words in clip range. Adjust boundaries to include words.</p>
      </div>
    );
  }

  return (
    <div className={embedded ? "flex-1 flex flex-col" : "w-80 flex-shrink-0 border-l border-gray-200 pl-4 flex flex-col max-h-[600px]"}>
      <h5 className="text-sm font-medium text-gray-700 mb-3">
        Word Editor ({words.length} word{words.length !== 1 ? 's' : ''})
        <span className="block text-xs font-normal text-gray-500 mt-1">
          Double-click any word to edit
        </span>
      </h5>

      {/* Word list */}
      <div className="flex-1 overflow-y-auto space-y-1">
        {words.map((word, idx) => {
          const isSelected = idx === selectedWordIndex;
          const isCurrent = idx === currentWordIndex;

          // Check if this word is edited by finding it in allWords and checking editedWordIndices
          const isEdited = allWords && Array.from(editedWordIndices).some(editedIdx => {
            const editedWord = allWords[editedIdx];
            return editedWord &&
                   editedWord.start === word.start &&
                   editedWord.end === word.end;
          });

          // Determine styling based on state priority: selected > current > default
          let className = 'p-2 rounded cursor-pointer transition-colors ';
          if (isSelected) {
            className += 'bg-blue-100 border border-blue-300';
          } else if (isCurrent) {
            className += 'bg-yellow-50 border border-yellow-300';
          } else {
            className += 'bg-gray-50 hover:bg-gray-100 border border-transparent';
          }

          return (
            <div
              key={`${word.start}-${word.end}-${idx}`}
              ref={isSelected ? selectedRef : isCurrent ? currentRef : null}
              onClick={() => onSelectWord(idx)}
              onDoubleClick={() => onSelectWord(idx)}
              className={className}
              title="Double-click to edit this word"
            >
              {isSelected ? (
                // Inline editing mode when selected
                <div className="space-y-1">
                  <input
                    type="text"
                    value={editingText}
                    onChange={(e) => setEditingText(e.target.value)}
                    onKeyDown={handleKeyDown}
                    onBlur={handleBlur}
                    className="w-full px-2 py-1.5 text-sm border border-blue-300 rounded focus:outline-none focus:border-blue-500"
                    placeholder="Edit word..."
                    autoFocus
                    title="Click away or press Enter to apply. Esc to cancel."
                  />
                  <div className="text-xs text-gray-500">
                    {word.start.toFixed(2)}s - {word.end.toFixed(2)}s • #{idx + 1}
                  </div>
                </div>
              ) : (
                // Normal display mode
                <div className="flex items-start justify-between gap-2">
                  <div className="flex-1 min-w-0">
                    <div className="text-sm text-gray-900 truncate">
                      {word.text}
                      {isEdited && (
                        <span className="ml-1 text-xs text-blue-600">●</span>
                      )}
                    </div>
                    <div className="text-xs text-gray-500 mt-0.5">
                      {word.start.toFixed(2)}s - {word.end.toFixed(2)}s
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5 flex-shrink-0">
                    <span className="text-xs text-gray-400">
                      #{idx + 1}
                    </span>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        onDeleteWord?.(idx);
                      }}
                      className="w-5 h-5 flex items-center justify-center text-gray-400 hover:text-red-600 hover:bg-red-50 rounded leading-none"
                      title="Delete word"
                      aria-label="Delete word"
                    >
                      ×
                    </button>
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Instructions */}
      <div className="mt-3 pt-3 border-t border-gray-200 text-xs text-gray-500">
        <p>Click a word to edit. Click away or Enter to apply.</p>
        <p className="mt-1">Clear text and apply (or click ×) to delete a word. Press Esc to cancel.</p>
        <div className="mt-2 flex items-center gap-3">
          <div className="flex items-center gap-1">
            <div className="w-3 h-3 bg-yellow-50 border border-yellow-300 rounded"></div>
            <span>Playing</span>
          </div>
          <div className="flex items-center gap-1">
            <div className="w-3 h-3 bg-blue-100 border border-blue-300 rounded"></div>
            <span>Selected</span>
          </div>
        </div>
      </div>
    </div>
  );
}

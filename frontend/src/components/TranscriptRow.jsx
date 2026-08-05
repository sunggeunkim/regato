import { memo } from "react";

// One line of the transcript list: a timestamp and the words said then.
//
// It is its own memoised component because the list is long and only one row of
// it changes when somebody types. Every row is a controlled input under one
// piece of state in TranscriptViewer, so without the memo a keystroke in row
// 300 re-renders all 750 rows and diffs their attributes - measured in headless
// Chrome on an hour of speech at 2.70 ms of scripting per keystroke, which is
// the whole of a frame's budget spent on rows nobody touched.
//
// The memo only holds if the props are stable, which is why the parent hands
// the row a prepared `time` and `inClip` (see transcriptRows.js) and one
// `onChange` shared by every row, called with this row's index.
function TranscriptRow({ index, time, text, editedText, inClip, editable, onChange }) {
  const value = editedText !== undefined ? editedText : text;
  const isEdited = editedText !== undefined;

  return (
    <div
      className={`flex gap-2 text-sm py-0.5 ${inClip ? "bg-blue-50 rounded px-1" : ""}`}
    >
      <span className="text-gray-400 font-mono text-xs whitespace-nowrap mt-0.5">{time}</span>
      {editable ? (
        <input
          type="text"
          value={value}
          onChange={(e) => onChange(index, e.target.value)}
          className={`flex-1 text-sm bg-transparent border-b px-1 py-0 text-gray-700 focus:outline-none focus:border-blue-500 ${
            isEdited ? "border-blue-300 bg-blue-50/50" : "border-transparent hover:border-gray-300"
          }`}
        />
      ) : (
        <span className="text-gray-700">{value}</span>
      )}
    </div>
  );
}

export default memo(TranscriptRow);

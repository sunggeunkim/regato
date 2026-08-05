import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import TranscriptRow from "./TranscriptRow";

// The row takes everything it shows as props and holds no state, so it renders
// to markup without a DOM - the pattern SceneGrid.test.jsx set here.
function markup(props) {
  return renderToStaticMarkup(
    <TranscriptRow
      index={3}
      time="1:05"
      text="the words said then"
      inClip={false}
      editable={false}
      onChange={() => {}}
      {...props}
    />
  );
}

describe("TranscriptRow", () => {
  it("is memoised, which is the whole reason it is a component of its own", () => {
    // Without this, a keystroke in one row re-renders every row on the page -
    // 750 of them for an hour of speech.
    expect(TranscriptRow.$$typeof).toBe(Symbol.for("react.memo"));
  });

  it("shows the timestamp and the words", () => {
    const html = markup({});
    expect(html).toContain("1:05");
    expect(html).toContain("the words said then");
  });

  it("draws an editable row as an input carrying the segment's text", () => {
    const html = markup({ editable: true });
    expect(html).toContain("<input");
    expect(html).toContain('value="the words said then"');
  });

  it("draws a read-only row as text with no input", () => {
    const html = markup({ editable: false });
    expect(html).not.toContain("<input");
    expect(html).toContain("the words said then");
  });

  it("prefers the edited text over the segment's own, and marks the row as edited", () => {
    const html = markup({ editable: true, editedText: "what the user typed" });
    expect(html).toContain('value="what the user typed"');
    expect(html).not.toContain("the words said then");
    expect(html).toContain("border-blue-300");
  });

  it("highlights a row a clip covers, and leaves the rest plain", () => {
    expect(markup({ inClip: true })).toContain("bg-blue-50");
    expect(markup({ inClip: false })).not.toContain("bg-blue-50");
  });

  it("treats an edit back to the original text as still an edit until the parent says otherwise", () => {
    // The parent owns that decision (it drops the entry when the text matches
    // again); the row only draws what it is handed.
    const html = markup({ editable: true, editedText: "the words said then" });
    expect(html).toContain("border-blue-300");
  });
});

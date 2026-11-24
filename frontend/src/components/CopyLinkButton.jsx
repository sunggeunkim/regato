import { useEffect, useRef, useState } from "react";
import { clipUrl } from "../clipLink";
import { copyText } from "../clipboard";

const COPIED_FOR_MS = 2000;

// Copies a clip link, `/jobs/:jobId/clips/:clipId`, to the clipboard. When the
// browser will not allow that, the link is shown in a text field instead so it
// can still be copied by hand.
export default function CopyLinkButton({ jobId, clipId }) {
  const [state, setState] = useState("idle"); // idle | copied | manual
  const timer = useRef(null);
  const url = clipUrl(window.location.origin, jobId, clipId);

  useEffect(() => () => clearTimeout(timer.current), []);

  const handleCopy = async () => {
    clearTimeout(timer.current);
    if (await copyText(navigator.clipboard, url)) {
      setState("copied");
      timer.current = setTimeout(() => setState("idle"), COPIED_FOR_MS);
    } else {
      setState("manual");
    }
  };

  return (
    <>
      <button
        type="button"
        onClick={handleCopy}
        className="bg-gray-100 hover:bg-gray-200 text-gray-700 text-sm px-3 py-1.5 rounded transition-colors"
        title="Copy a link that opens this job with this clip at the top"
      >
        🔗 {state === "copied" ? "Copied!" : "Copy link"}
      </button>
      {state === "manual" && (
        <input
          type="text"
          readOnly
          value={url}
          aria-label="Clip link"
          autoFocus
          onFocus={(e) => e.target.select()}
          className="basis-full text-xs bg-white border border-gray-300 rounded px-2 py-1 text-gray-700 focus:outline-none focus:border-blue-500"
        />
      )}
    </>
  );
}

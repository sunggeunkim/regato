import { useState, useEffect } from "react";
import LoadingSpinner from "./LoadingSpinner";

/** Render a page once its own chunk has arrived. See pageChunk.js for why the
 *  module is fetched here rather than by React.lazy. */
export default function ChunkedPage({ chunk }) {
  const [Component, setComponent] = useState(() => chunk.component);

  useEffect(() => {
    if (Component) return;
    let alive = true;
    // setState with a function argument would call the component, so the
    // updater has to return it rather than be it.
    chunk.load().then((loaded) => alive && setComponent(() => loaded));
    return () => {
      alive = false;
    };
  }, [chunk, Component]);

  if (!Component) return <LoadingSpinner />;
  return <Component />;
}

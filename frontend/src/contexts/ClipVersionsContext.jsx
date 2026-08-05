import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { getClipVersions, getVersionsForClips } from "../api";

/**
 * The saved versions of the clips on one page, fetched once for all of them.
 *
 * Every clip card shows a version dropdown, so every card needs its clip's
 * versions - and a card that fetches its own turns a page of twenty clips into
 * twenty authenticated requests fired the moment the list mounts. Each of those
 * costs the server an auth check, a clip fetch and an access decision before it
 * reads the one small document the card is actually after.
 *
 * A page wraps its list in `ClipVersionsProvider` with the ids it is showing;
 * the cards read from the shared answer through `useClipVersions`. A card
 * rendered without a provider still fetches its own, so the component stays
 * usable on its own.
 */
const ClipVersionsContext = createContext(null);

const EMPTY = { versions: [], active_version: null };

export function ClipVersionsProvider({ clipIds, children }) {
  const [byClip, setByClip] = useState({});
  // The ids already asked about, so a list that grows - a job page rendering
  // each clip as the pipeline finishes it - asks about the new ones rather
  // than about all of them again. Without this, N clips arriving one at a time
  // would read N*(N+1)/2 documents to fill a map of N.
  const asked = useRef(new Set());

  // The ids as one string, so a parent re-rendering with an equal-but-new
  // array does not re-fetch the page's versions.
  const key = (clipIds || []).join(",");

  useEffect(() => {
    const wanted = key ? key.split(",") : [];
    const missing = wanted.filter((id) => !asked.current.has(id));
    if (missing.length === 0) return undefined;
    missing.forEach((id) => asked.current.add(id));

    let cancelled = false;
    getVersionsForClips(missing)
      .then((data) => {
        if (!cancelled) setByClip((prev) => ({ ...prev, ...(data.clips || {}) }));
      })
      .catch((err) => {
        console.error("Failed to load clip versions:", err);
        // Let a later list change try again rather than leaving these cards
        // permanently without their versions.
        missing.forEach((id) => asked.current.delete(id));
      });
    return () => {
      cancelled = true;
    };
  }, [key]);

  const reload = useCallback(async (clipId) => {
    const data = await getClipVersions(clipId);
    setByClip((prev) => ({ ...prev, [clipId]: data }));
    return data;
  }, []);

  const setActive = useCallback((clipId, versionName) => {
    setByClip((prev) => ({
      ...prev,
      [clipId]: { ...(prev[clipId] || EMPTY), active_version: versionName },
    }));
  }, []);

  const value = useMemo(() => ({ byClip, reload, setActive }), [byClip, reload, setActive]);
  return <ClipVersionsContext.Provider value={value}>{children}</ClipVersionsContext.Provider>;
}

export function useClipVersions(clipId) {
  const shared = useContext(ClipVersionsContext);
  const alone = shared === null;
  const [own, setOwn] = useState(null);

  const loadOwn = useCallback(async () => {
    try {
      const data = await getClipVersions(clipId);
      setOwn(data);
      return data;
    } catch (err) {
      console.error("Failed to load versions:", err);
      setOwn(EMPTY);
      return EMPTY;
    }
  }, [clipId]);

  useEffect(() => {
    if (alone) loadOwn();
  }, [alone, loadOwn]);

  const entry = (alone ? own : shared.byClip[clipId]) || EMPTY;

  const reload = useCallback(
    () => (alone ? loadOwn() : shared.reload(clipId)),
    [alone, loadOwn, shared, clipId]
  );

  const setActiveVersion = useCallback(
    (versionName) => {
      if (alone) setOwn((prev) => ({ ...(prev || EMPTY), active_version: versionName }));
      else shared.setActive(clipId, versionName);
    },
    [alone, shared, clipId]
  );

  return {
    versions: entry.versions || [],
    activeVersion: entry.active_version ?? null,
    reload,
    setActiveVersion,
  };
}

// Where the browser remembers which upload it was in the middle of.
//
// A page that reloads forgets everything, including the file it was sending -
// browsers keep no re-openable handle on one. What can survive is the id of
// the transfer, so that when the user picks the same file again it carries on
// from the server's offset instead of starting an 849 MB upload over.
//
// Every call is guarded. localStorage throws rather than degrading in private
// browsing and when a quota is full, and a failure to remember an upload is
// not a reason to fail the upload: the worst it costs is starting again.

const memory = new Map();

function backing() {
  try {
    if (typeof localStorage !== "undefined") return localStorage;
  } catch {
    // Blocked by the browser. Fall through to memory.
  }
  return null;
}

export const uploadStore = {
  get(key) {
    const store = backing();
    if (store) {
      try {
        const raw = store.getItem(key);
        if (raw) return JSON.parse(raw);
      } catch {
        // Unreadable or not JSON. Fall through: memory may still have it.
      }
    }
    // Also consulted when the browser *has* localStorage but refused the
    // write - a full quota, or private browsing. Reading only from the store
    // in that case would make the fallback write-only, and a resume in the
    // same page session would start a second upload of a file already on its
    // way up.
    return memory.get(key);
  },

  set(key, value) {
    const store = backing();
    if (!store) return void memory.set(key, value);
    try {
      store.setItem(key, JSON.stringify(value));
    } catch {
      // Out of quota, or refused. The upload still works, it just cannot be
      // resumed after a reload.
      memory.set(key, value);
    }
  },

  remove(key) {
    memory.delete(key);
    const store = backing();
    if (!store) return;
    try {
      store.removeItem(key);
    } catch {
      // Nothing to do about it, and nothing depends on it.
    }
  },
};

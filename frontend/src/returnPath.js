// Where a signed-out person was going when they were sent to sign in, so the
// app can take them there afterwards instead of to the dashboard.

const KEY = "regamoment.returnPath";

// `storage` is sessionStorage in the app: it belongs to the one tab, and
// survives the round trip through Google's sign-in page.
export function rememberReturnPath(storage, path) {
  storage.setItem(KEY, path);
}

// The path to go to now that the person is signed in, or null. It is cleared
// as it is read, so it is used once.
export function takeReturnPath(storage) {
  const path = storage.getItem(KEY);
  storage.removeItem(KEY);
  // Checked here, where it is used, because anything on this origin can write
  // to sessionStorage.
  return isSafeReturnPath(path) ? path : null;
}

// Whether `path` is somewhere inside this app, and so safe to send someone to
// after they sign in.
//
// One leading slash and then no second one, no backslash (browsers read it as
// a slash) and no whitespace or control character (browsers strip those, which
// can leave a `//` behind). Anything else could name another site.
export function isSafeReturnPath(path) {
  return /^\/(?!\/)/.test(path) && !/[\\\s\u0000-\u001f\u007f]/.test(path);
}

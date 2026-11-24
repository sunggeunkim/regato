// Putting text on the clipboard, and saying whether that worked, so a caller
// that cannot copy can show the text for the person to copy by hand.
//
// `clipboard` is navigator.clipboard in the app.
export async function copyText(clipboard, text) {
  try {
    await clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

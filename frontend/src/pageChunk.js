// A page and the import that fetches it.
//
// The app is split so that a visitor downloads the page they opened rather
// than every page there is. The obvious way to write that is React.lazy inside
// a Suspense boundary, and it costs a fixed pause that has nothing to do with
// the network: a lazy component suspends on its first render even when its
// module has already arrived, React commits the fallback, and it then holds
// that fallback on screen for a further 300 ms before swapping the page in.
// Measured in headless Chrome on the dashboard, with the chunk on disk at
// 92 ms: the page's own requests started at 405 ms, against 137 ms for the
// unsplit build.
//
// So the module is loaded here rather than by React, and the page is rendered
// once it is actually here. Nothing suspends, so nothing is throttled.
//
// `load` is idempotent: it returns the same promise while the request is in
// flight and the component itself once it has arrived, so a preload started
// before anything rendered and the render that later wants the page are the
// same single request.
export function pageChunk(importModule) {
  let component = null;
  let pending = null;
  return {
    get component() {
      return component;
    },
    load() {
      if (component) return Promise.resolve(component);
      pending ??= importModule().then((module) => {
        component = module.default;
        return component;
      });
      return pending;
    },
  };
}

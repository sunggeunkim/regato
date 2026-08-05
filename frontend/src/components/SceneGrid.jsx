const THUMB_WIDTH = 480;
const THUMB_HEIGHT = 270;

function formatTime(seconds) {
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

/**
 * The scene picker's grid of cells.
 *
 * Split out of SceneViewer because it is the one part worth pinning: a detected
 * hour of video runs to hundreds of scenes, and the grid renders a cell for
 * every one of them while about a dozen are on screen. Each thumbnail is an
 * authenticated request that costs the server an auth check, an access check
 * and a fetch from the object store, so a picker that asks for all of them the
 * moment it opens spends hundreds of round trips on pictures nobody has scrolled
 * to yet. `loading="lazy"` is what makes the browser wait until a cell is near
 * the viewport before asking.
 *
 * The cell's size is given on the element as well as in the class list, because
 * a lazy image with no intrinsic size has nothing to lay out around - the page
 * would settle, then jump as each picture arrives.
 *
 * It takes its scenes as a prop and holds no state of its own, so it can be
 * rendered to markup in a test without a DOM or a fetch.
 */
export default function SceneGrid({ scenes, selectedIndices, onToggle }) {
  return (
    <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3">
      {scenes.map((scene, index) => (
        <div
          key={index}
          onClick={() => onToggle(index)}
          className={`relative border-2 rounded-lg overflow-hidden cursor-pointer transition-colors ${
            selectedIndices.has(index)
              ? "border-teal-500 bg-teal-50"
              : "border-gray-200 hover:border-gray-300"
          }`}
        >
          {/* Thumbnail */}
          {scene.thumbnail_url ? (
            <img
              src={scene.thumbnail_url}
              alt={`Scene ${index + 1}`}
              loading="lazy"
              decoding="async"
              width={THUMB_WIDTH}
              height={THUMB_HEIGHT}
              className="w-full h-24 object-cover"
            />
          ) : (
            <div className="w-full h-24 bg-gray-100 flex items-center justify-center">
              <span className="text-gray-400 text-xs">No thumbnail</span>
            </div>
          )}

          {/* Selection indicator */}
          <div className="absolute top-1 right-1">
            <div
              className={`w-5 h-5 rounded-full border-2 flex items-center justify-center ${
                selectedIndices.has(index)
                  ? "bg-teal-500 border-teal-500"
                  : "bg-white/80 border-gray-300"
              }`}
            >
              {selectedIndices.has(index) && (
                <svg
                  className="w-3 h-3 text-white"
                  fill="none"
                  viewBox="0 0 24 24"
                  stroke="currentColor"
                  strokeWidth={3}
                >
                  <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
                </svg>
              )}
            </div>
          </div>

          {/* Scene info */}
          <div className="p-2">
            <p className="text-xs font-medium text-gray-700">Scene {index + 1}</p>
            <p className="text-xs text-gray-400">
              {formatTime(scene.start_time)} - {formatTime(scene.end_time)}
              <span className="ml-1">({Math.round(scene.end_time - scene.start_time)}s)</span>
            </p>
          </div>
        </div>
      ))}
    </div>
  );
}

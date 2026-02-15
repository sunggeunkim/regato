import { useState, useEffect, useRef } from "react";
import { uploadOverlay, listOverlays, deleteOverlay } from "../api";

export default function OverlayManager({ projectId }) {
  const [overlays, setOverlays] = useState([]);
  const [uploading, setUploading] = useState(false);
  const [overlayType, setOverlayType] = useState("intro");
  const [duration, setDuration] = useState(2);
  const fileInputRef = useRef(null);

  const fetchOverlays = async () => {
    const data = await listOverlays(projectId);
    setOverlays(data.overlays || []);
  };

  useEffect(() => {
    if (projectId) fetchOverlays();
  }, [projectId]);

  const handleUpload = async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    setUploading(true);
    try {
      await uploadOverlay(projectId, file, overlayType, duration);
      fetchOverlays();
    } catch (err) {
      console.error("Failed to upload overlay:", err);
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const handleDelete = async (overlayId) => {
    if (!confirm("Delete this overlay?")) return;
    await deleteOverlay(overlayId);
    fetchOverlays();
  };

  return (
    <div className="border border-gray-200 rounded-lg p-4 space-y-3">
      <h3 className="text-sm font-medium text-gray-700">Intro/Outro Overlays</h3>

      <div className="flex items-center gap-3">
        <select
          value={overlayType}
          onChange={(e) => setOverlayType(e.target.value)}
          className="text-sm bg-white border border-gray-300 rounded px-2 py-1 text-gray-700 focus:outline-none focus:border-blue-500"
        >
          <option value="intro">Intro</option>
          <option value="outro">Outro</option>
        </select>
        <div className="flex items-center gap-1">
          <input
            type="number"
            value={duration}
            onChange={(e) => setDuration(parseFloat(e.target.value) || 2)}
            min="0.5"
            max="10"
            step="0.5"
            className="w-16 text-sm bg-white border border-gray-300 rounded px-2 py-1 text-gray-700 focus:outline-none focus:border-blue-500"
          />
          <span className="text-xs text-gray-400">sec (images)</span>
        </div>
        <label className="text-sm text-blue-600 hover:text-blue-700 cursor-pointer">
          {uploading ? "Uploading..." : "+ Upload"}
          <input
            ref={fileInputRef}
            type="file"
            accept="image/*,video/*"
            className="hidden"
            onChange={handleUpload}
            disabled={uploading}
          />
        </label>
      </div>

      {overlays.length === 0 && (
        <p className="text-xs text-gray-400">No overlays uploaded yet.</p>
      )}

      {overlays.map((ov) => (
        <div
          key={ov.id}
          className="flex items-center justify-between bg-gray-50 rounded px-3 py-2"
        >
          <div className="flex items-center gap-3">
            <span className={`text-xs px-2 py-0.5 rounded-full ${
              ov.overlay_type === "intro"
                ? "bg-green-100 text-green-700"
                : "bg-purple-100 text-purple-700"
            }`}>
              {ov.overlay_type}
            </span>
            <span className="text-sm text-gray-700 truncate max-w-xs">
              {ov.original_name}
            </span>
            <span className="text-xs text-gray-400">
              {ov.media_type} &middot; {ov.duration.toFixed(1)}s
            </span>
          </div>
          <button
            onClick={() => handleDelete(ov.id)}
            className="text-xs text-red-400 hover:text-red-600"
          >
            Delete
          </button>
        </div>
      ))}
    </div>
  );
}

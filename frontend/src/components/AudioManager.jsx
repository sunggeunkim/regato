import { useState, useEffect, useRef } from "react";
import { uploadAudio, listAudio, deleteAudio } from "../api";

export default function AudioManager({ projectId }) {
  const [tracks, setTracks] = useState([]);
  const [uploading, setUploading] = useState(false);
  const fileInputRef = useRef(null);

  const fetchTracks = async () => {
    const data = await listAudio(projectId);
    setTracks(data.tracks || []);
  };

  useEffect(() => {
    if (projectId) fetchTracks();
  }, [projectId]);

  const handleUpload = async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    setUploading(true);
    try {
      await uploadAudio(projectId, file);
      fetchTracks();
    } catch (err) {
      console.error("Failed to upload audio:", err);
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const handleDelete = async (trackId) => {
    if (!confirm("Delete this audio track?")) return;
    await deleteAudio(trackId);
    fetchTracks();
  };

  const formatDuration = (secs) => {
    if (!secs) return "--";
    const m = Math.floor(secs / 60);
    const s = Math.floor(secs % 60);
    return `${m}:${s.toString().padStart(2, "0")}`;
  };

  return (
    <div className="border border-gray-200 rounded-lg p-4 space-y-3">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-medium text-gray-700">Background Music</h3>
        <label className="text-sm text-blue-600 hover:text-blue-700 cursor-pointer">
          {uploading ? "Uploading..." : "+ Upload audio"}
          <input
            ref={fileInputRef}
            type="file"
            accept="audio/*"
            className="hidden"
            onChange={handleUpload}
            disabled={uploading}
          />
        </label>
      </div>

      {tracks.length === 0 && (
        <p className="text-xs text-gray-400">No audio tracks uploaded yet.</p>
      )}

      {tracks.map((track) => (
        <div
          key={track.id}
          className="flex items-center justify-between bg-gray-50 rounded px-3 py-2"
        >
          <div className="flex items-center gap-3">
            <span className="text-sm text-gray-700 truncate max-w-xs">
              {track.original_name}
            </span>
            <span className="text-xs text-gray-400">
              {formatDuration(track.duration)}
            </span>
          </div>
          <button
            onClick={() => handleDelete(track.id)}
            className="text-xs text-red-400 hover:text-red-600"
          >
            Delete
          </button>
        </div>
      ))}
    </div>
  );
}

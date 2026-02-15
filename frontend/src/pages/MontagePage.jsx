import { useState, useEffect } from "react";
import Navbar from "../components/Navbar";
import { searchClips, createMontage, getMontage } from "../api";

export default function MontagePage() {
  const [clips, setClips] = useState([]);
  const [selected, setSelected] = useState([]);
  const [transition, setTransition] = useState("cut");
  const [montageId, setMontageId] = useState(null);
  const [montage, setMontage] = useState(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    searchClips({ perPage: 50 }).then((data) => setClips(data.clips || []));
  }, []);

  useEffect(() => {
    if (!montageId) return;
    const interval = setInterval(async () => {
      const data = await getMontage(montageId);
      setMontage(data);
      if (data.status === "complete" || data.status === "failed") {
        clearInterval(interval);
      }
    }, 2000);
    return () => clearInterval(interval);
  }, [montageId]);

  const toggleClip = (clipId) => {
    setSelected((prev) =>
      prev.includes(clipId)
        ? prev.filter((id) => id !== clipId)
        : [...prev, clipId]
    );
  };

  const moveClip = (index, direction) => {
    const newSelected = [...selected];
    const newIndex = index + direction;
    if (newIndex < 0 || newIndex >= newSelected.length) return;
    [newSelected[index], newSelected[newIndex]] = [newSelected[newIndex], newSelected[index]];
    setSelected(newSelected);
  };

  const handleCreate = async () => {
    if (selected.length < 2) return;
    setLoading(true);
    try {
      const data = await createMontage(selected, transition);
      setMontageId(data.id);
    } catch (err) {
      console.error(err);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-gray-50">
      <Navbar />
      <div className="max-w-4xl mx-auto px-4 py-8">
        <h1 className="text-2xl font-bold text-gray-900 mb-6">Montage</h1>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
          {/* Clip picker */}
          <div>
            <h2 className="text-sm font-semibold text-gray-700 mb-3">Available Clips</h2>
            <div className="space-y-2 max-h-96 overflow-y-auto">
              {clips.map((clip) => (
                <div
                  key={clip.id}
                  onClick={() => toggleClip(clip.id)}
                  className={`border rounded-lg p-2 cursor-pointer text-sm ${
                    selected.includes(clip.id)
                      ? "border-blue-500 bg-blue-50"
                      : "border-gray-200 hover:border-gray-300"
                  }`}
                >
                  <p className="font-medium text-gray-900">{clip.title}</p>
                  <p className="text-xs text-gray-400">{Math.round(clip.duration)}s</p>
                </div>
              ))}
            </div>
          </div>

          {/* Selected order + controls */}
          <div>
            <h2 className="text-sm font-semibold text-gray-700 mb-3">
              Compilation Order ({selected.length} clips)
            </h2>
            <div className="space-y-1 mb-4">
              {selected.map((clipId, i) => {
                const clip = clips.find((c) => c.id === clipId);
                return (
                  <div
                    key={clipId}
                    className="flex items-center gap-2 border border-gray-200 rounded p-2 text-sm"
                  >
                    <span className="text-gray-400 w-5">{i + 1}.</span>
                    <span className="flex-1 text-gray-700">{clip?.title || clipId}</span>
                    <button
                      onClick={() => moveClip(i, -1)}
                      disabled={i === 0}
                      className="text-xs text-gray-400 hover:text-gray-700 disabled:opacity-30"
                    >
                      Up
                    </button>
                    <button
                      onClick={() => moveClip(i, 1)}
                      disabled={i === selected.length - 1}
                      className="text-xs text-gray-400 hover:text-gray-700 disabled:opacity-30"
                    >
                      Down
                    </button>
                    <button
                      onClick={() => toggleClip(clipId)}
                      className="text-xs text-red-400 hover:text-red-600"
                    >
                      Remove
                    </button>
                  </div>
                );
              })}
            </div>

            <div className="flex items-center gap-3 mb-4">
              <span className="text-sm text-gray-500">Transition:</span>
              {["cut", "fade", "dissolve"].map((t) => (
                <button
                  key={t}
                  onClick={() => setTransition(t)}
                  className={`text-sm px-3 py-1 rounded-full ${
                    transition === t
                      ? "bg-blue-600 text-white"
                      : "bg-gray-200 text-gray-600 hover:bg-gray-300"
                  }`}
                >
                  {t.charAt(0).toUpperCase() + t.slice(1)}
                </button>
              ))}
            </div>

            <button
              onClick={handleCreate}
              disabled={selected.length < 2 || loading}
              className="w-full bg-blue-600 hover:bg-blue-700 disabled:bg-gray-200 disabled:text-gray-400 text-white font-medium py-2 rounded-lg"
            >
              {loading ? "Creating..." : "Create Montage"}
            </button>

            {montage && (
              <div className="mt-4 p-3 border border-gray-200 rounded-lg">
                <p className="text-sm text-gray-700">
                  Status: <span className="font-medium">{montage.status}</span>
                </p>
                {montage.status === "failed" && (
                  <p className="text-sm text-red-500 mt-1">{montage.error}</p>
                )}
                {montage.status === "complete" && montage.download_url && (
                  <a
                    href={montage.download_url}
                    download
                    className="inline-block mt-2 text-sm bg-green-600 text-white px-3 py-1 rounded hover:bg-green-700"
                  >
                    Download Montage
                  </a>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

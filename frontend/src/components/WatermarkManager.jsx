import { useState, useEffect, useCallback, useRef } from "react";
import { getWatermark, uploadWatermark, deleteWatermark } from "../api";

export default function WatermarkManager({ projectId }) {
  const [watermark, setWatermark] = useState(null);
  const [position, setPosition] = useState("bottom-right");
  const [opacity, setOpacity] = useState(50);
  const fileRef = useRef();

  const fetch = useCallback(async () => {
    try {
      const data = await getWatermark(projectId);
      setWatermark(data.watermark || null);
    } catch { setWatermark(null); }
  }, [projectId]);

  useEffect(() => { fetch(); }, [fetch]);

  const handleUpload = async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    await uploadWatermark(projectId, file, position, opacity / 100);
    fetch();
  };

  const handleDelete = async () => {
    if (!watermark) return;
    await deleteWatermark(watermark.id);
    setWatermark(null);
  };

  return (
    <div className="border border-gray-200 rounded-lg p-4">
      <h3 className="text-sm font-semibold text-gray-700 mb-3">Watermark</h3>
      {watermark ? (
        <div className="space-y-2">
          <p className="text-sm text-gray-600">{watermark.original_name}</p>
          <p className="text-xs text-gray-400">Position: {watermark.position} | Opacity: {Math.round(watermark.opacity * 100)}%</p>
          <button onClick={handleDelete} className="text-xs text-red-400 hover:text-red-600">Remove watermark</button>
        </div>
      ) : (
        <div className="space-y-2">
          <div className="flex items-center gap-3">
            <select value={position} onChange={e => setPosition(e.target.value)} className="text-sm bg-white border border-gray-300 rounded px-2 py-1 text-gray-700">
              <option value="top-left">Top Left</option>
              <option value="top-right">Top Right</option>
              <option value="bottom-left">Bottom Left</option>
              <option value="bottom-right">Bottom Right</option>
            </select>
            <label className="flex items-center gap-1 text-xs text-gray-500">
              Opacity
              <input type="range" min="10" max="100" value={opacity} onChange={e => setOpacity(parseInt(e.target.value))} className="w-20" />
              <span>{opacity}%</span>
            </label>
          </div>
          <button onClick={() => fileRef.current?.click()} className="text-sm text-blue-600 hover:text-blue-700">Upload logo image</button>
          <input ref={fileRef} type="file" accept="image/*" className="hidden" onChange={handleUpload} />
        </div>
      )}
    </div>
  );
}

import { useState, useEffect, useCallback } from "react";
import { listTemplates, deleteTemplate } from "../api";

const MODE_LABELS = { ai: "AI", manual: "Manual" };

export default function TemplateManager({ projectId }) {
  const [templates, setTemplates] = useState([]);

  const fetchTemplates = useCallback(async () => {
    const data = await listTemplates(projectId);
    setTemplates(data.templates || []);
  }, [projectId]);

  useEffect(() => { fetchTemplates(); }, [fetchTemplates]);

  const handleDelete = async (id) => {
    await deleteTemplate(id);
    fetchTemplates();
  };

  const captionLabel = (captionStyle) => {
    if (!captionStyle) return "Default";
    if (captionStyle.disabled) return "Off";
    return "Custom";
  };

  return (
    <div className="border border-gray-200 rounded-lg p-4">
      <div className="flex items-center justify-between mb-3">
        <h3 className="text-sm font-semibold text-gray-700">Templates</h3>
        <span className="text-xs text-gray-400">Save from the form above</span>
      </div>
      {templates.length === 0 ? (
        <p className="text-xs text-gray-400">No templates yet. Use "Save as template" in the upload form to create one.</p>
      ) : (
        <div className="space-y-2">
          {templates.map(t => (
            <div key={t.id} className="border border-gray-100 rounded-lg p-3">
              <div className="flex items-center justify-between">
                <span className="text-sm font-medium text-gray-700">{t.name}</span>
                <button onClick={() => handleDelete(t.id)} className="text-xs text-red-400 hover:text-red-600">Delete</button>
              </div>
              <div className="flex flex-wrap gap-2 mt-1.5">
                {t.platforms?.map(p => (
                  <span key={p} className="text-xs bg-gray-100 text-gray-600 px-2 py-0.5 rounded-full">{p}</span>
                ))}
                <span className="text-xs bg-blue-50 text-blue-600 px-2 py-0.5 rounded-full">
                  {MODE_LABELS[t.mode] || t.mode}
                </span>
                <span className="text-xs bg-gray-50 text-gray-500 px-2 py-0.5 rounded-full">
                  Captions: {captionLabel(t.caption_style)}
                </span>
                <span className="text-xs bg-gray-50 text-gray-500 px-2 py-0.5 rounded-full">
                  {t.min_clip_duration}-{t.max_clip_duration}s
                </span>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

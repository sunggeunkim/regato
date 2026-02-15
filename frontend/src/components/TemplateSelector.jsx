import { useState, useEffect } from "react";
import { listTemplates } from "../api";

export default function TemplateSelector({ projectId, onSelect }) {
  const [templates, setTemplates] = useState([]);

  useEffect(() => {
    if (!projectId) return;
    listTemplates(projectId).then(data => setTemplates(data.templates || []));
  }, [projectId]);

  if (!templates.length) return null;

  return (
    <div className="flex items-center gap-2">
      <span className="text-sm text-gray-500">Load template:</span>
      <select
        onChange={(e) => {
          const t = templates.find(t => t.id === e.target.value);
          if (t) onSelect(t);
        }}
        defaultValue=""
        className="text-sm bg-white border border-gray-300 rounded px-2 py-1 text-gray-700 focus:outline-none focus:border-blue-500"
      >
        <option value="" disabled>Select template...</option>
        {templates.map(t => (
          <option key={t.id} value={t.id}>{t.name}</option>
        ))}
      </select>
    </div>
  );
}

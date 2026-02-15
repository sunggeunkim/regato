import { useState, useEffect, useCallback } from "react";
import { listTemplates, createTemplate, deleteTemplate } from "../api";

export default function TemplateManager({ projectId }) {
  const [templates, setTemplates] = useState([]);
  const [showCreate, setShowCreate] = useState(false);
  const [name, setName] = useState("");

  const fetch = useCallback(async () => {
    const data = await listTemplates(projectId);
    setTemplates(data.templates || []);
  }, [projectId]);

  useEffect(() => { fetch(); }, [fetch]);

  const handleCreate = async (e) => {
    e.preventDefault();
    if (!name.trim()) return;
    await createTemplate(projectId, { name: name.trim() });
    setName("");
    setShowCreate(false);
    fetch();
  };

  const handleDelete = async (id) => {
    await deleteTemplate(id);
    fetch();
  };

  return (
    <div className="border border-gray-200 rounded-lg p-4">
      <div className="flex items-center justify-between mb-3">
        <h3 className="text-sm font-semibold text-gray-700">Templates</h3>
        <button onClick={() => setShowCreate(!showCreate)} className="text-sm text-blue-600 hover:text-blue-700">
          {showCreate ? "Cancel" : "+ New"}
        </button>
      </div>
      {showCreate && (
        <form onSubmit={handleCreate} className="flex gap-2 mb-3">
          <input value={name} onChange={e => setName(e.target.value)} placeholder="Template name" className="flex-1 text-sm bg-white border border-gray-300 rounded px-2 py-1 focus:outline-none focus:border-blue-500" />
          <button type="submit" className="text-sm bg-blue-600 text-white px-3 py-1 rounded hover:bg-blue-700">Save</button>
        </form>
      )}
      {templates.length === 0 ? (
        <p className="text-xs text-gray-400">No templates yet</p>
      ) : (
        <div className="space-y-1">
          {templates.map(t => (
            <div key={t.id} className="flex items-center justify-between text-sm py-1">
              <span className="text-gray-700">{t.name}</span>
              <button onClick={() => handleDelete(t.id)} className="text-xs text-red-400 hover:text-red-600">Delete</button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

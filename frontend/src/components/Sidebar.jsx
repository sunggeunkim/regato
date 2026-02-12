import { useState } from "react";
import { Link, useLocation } from "react-router-dom";

export default function Sidebar({ projects, onCreateProject, onRefresh }) {
  const location = useLocation();
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("");

  const handleCreate = async (e) => {
    e.preventDefault();
    if (!newName.trim()) return;
    await onCreateProject(newName.trim());
    setNewName("");
    setCreating(false);
    onRefresh();
  };

  return (
    <aside className="w-56 flex-shrink-0">
      <div className="bg-gray-900 border border-gray-800 rounded-lg p-3">
        <Link
          to="/"
          className={`block px-3 py-2 rounded text-sm ${
            location.pathname === "/"
              ? "bg-blue-600/20 text-blue-400"
              : "text-gray-400 hover:text-gray-200"
          }`}
        >
          All Jobs
        </Link>

        <div className="mt-3 mb-1 px-3 flex items-center justify-between">
          <span className="text-xs font-medium text-gray-500 uppercase tracking-wide">
            Projects
          </span>
          <button
            onClick={() => setCreating(!creating)}
            className="text-gray-500 hover:text-gray-300 text-lg leading-none"
          >
            +
          </button>
        </div>

        {creating && (
          <form onSubmit={handleCreate} className="px-2 mb-2">
            <input
              autoFocus
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="Project name"
              className="w-full bg-gray-800 border border-gray-700 rounded px-2 py-1 text-sm text-white placeholder-gray-500 focus:outline-none focus:border-blue-500"
              onKeyDown={(e) => e.key === "Escape" && setCreating(false)}
            />
          </form>
        )}

        {projects.map((p) => (
          <Link
            key={p.id}
            to={`/projects/${p.id}`}
            className={`block px-3 py-2 rounded text-sm ${
              location.pathname === `/projects/${p.id}`
                ? "bg-blue-600/20 text-blue-400"
                : "text-gray-400 hover:text-gray-200"
            }`}
          >
            <span>{p.name}</span>
            {p.job_count > 0 && (
              <span className="ml-1 text-xs text-gray-600">({p.job_count})</span>
            )}
          </Link>
        ))}

        {projects.length === 0 && !creating && (
          <p className="px-3 py-2 text-xs text-gray-600">No projects yet</p>
        )}
      </div>
    </aside>
  );
}

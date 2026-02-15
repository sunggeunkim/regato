import { useState, useEffect, useCallback } from "react";
import { useNavigate } from "react-router-dom";
import Navbar from "../components/Navbar";
import { useAuth } from "../contexts/AuthContext";
import { listProjects, createProject } from "../api";

export default function DashboardPage() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const [projects, setProjects] = useState([]);
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("");

  const activeTenantId = user?.active_tenant_id || null;
  const scopeLabel = user?.active_tenant?.name || "Personal";

  const fetchProjects = useCallback(async () => {
    const data = await listProjects({ tenantId: activeTenantId });
    setProjects(data.projects);
  }, [activeTenantId]);

  useEffect(() => {
    fetchProjects();
  }, [fetchProjects]);

  const handleCreate = async (e) => {
    e.preventDefault();
    if (!newName.trim()) return;
    await createProject(newName.trim(), "");
    setNewName("");
    setCreating(false);
    fetchProjects();
  };

  return (
    <div className="min-h-screen bg-gray-50">
      <Navbar />
      <div className="max-w-5xl mx-auto px-4 py-8">
        <div className="flex items-center gap-3 mb-6">
          <h1 className="text-2xl font-bold text-gray-900">Projects</h1>
          <span className="text-sm bg-gray-100 text-gray-600 px-2.5 py-0.5 rounded-full">
            {scopeLabel}
          </span>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {projects.map((p) => (
            <div
              key={p.id}
              onClick={() => navigate(`/projects/${p.id}`)}
              className="bg-white border border-gray-200 rounded-lg p-5 cursor-pointer hover:border-blue-300 hover:shadow-md transition-all"
            >
              <h2 className="text-lg font-semibold text-gray-900">{p.name}</h2>
              <p className="text-sm text-gray-500 mt-1">
                {p.job_count || 0} job{p.job_count !== 1 ? "s" : ""}
              </p>
              <p className="text-xs text-gray-400 mt-2">
                {new Date(p.created_at).toLocaleDateString()}
              </p>
            </div>
          ))}

          {/* New Project card */}
          {creating ? (
            <form
              onSubmit={handleCreate}
              className="bg-white border-2 border-dashed border-blue-300 rounded-lg p-5 flex flex-col justify-center"
            >
              <input
                autoFocus
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                placeholder="Project name..."
                className="border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 placeholder-gray-400 focus:outline-none focus:border-blue-500"
                onKeyDown={(e) => {
                  if (e.key === "Escape") {
                    setCreating(false);
                    setNewName("");
                  }
                }}
              />
              <div className="flex gap-2 mt-3">
                <button
                  type="submit"
                  className="bg-blue-600 hover:bg-blue-700 text-white text-sm font-medium px-4 py-2 rounded-lg transition-colors"
                >
                  Create
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setCreating(false);
                    setNewName("");
                  }}
                  className="text-sm text-gray-500 hover:text-gray-700 px-4 py-2"
                >
                  Cancel
                </button>
              </div>
            </form>
          ) : (
            <button
              onClick={() => setCreating(true)}
              className="border-2 border-dashed border-gray-300 rounded-lg p-5 flex flex-col items-center justify-center text-gray-400 hover:border-blue-400 hover:text-blue-500 transition-colors cursor-pointer min-h-[120px]"
            >
              <span className="text-3xl leading-none mb-1">+</span>
              <span className="text-sm font-medium">New Project</span>
            </button>
          )}
        </div>

        {projects.length === 0 && !creating && (
          <p className="text-center text-gray-400 py-12">
            {activeTenantId
              ? `No projects in ${scopeLabel} yet. Create one to get started.`
              : "Create your first project to get started."}
          </p>
        )}
      </div>
    </div>
  );
}

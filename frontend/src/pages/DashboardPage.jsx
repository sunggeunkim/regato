import { useState, useEffect, useCallback } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import Navbar from "../components/Navbar";
import { useAuth } from "../contexts/AuthContext";
import {
  listProjects,
  createProject,
  updateProject,
  listJobs,
  createJobFromURL,
} from "../api";
import { statusLabel } from "../jobStatus";

function timeAgo(dateStr) {
  if (!dateStr) return null;
  const seconds = Math.floor((Date.now() - new Date(dateStr).getTime()) / 1000);
  if (seconds < 60) return "just now";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days}d ago`;
  const months = Math.floor(days / 30);
  return `${months}mo ago`;
}

const STATUS_COLORS = {
  queued: "bg-gray-100 text-gray-600",
  downloading: "bg-blue-100 text-blue-700",
  waiting_for_gpu: "bg-blue-50 text-blue-600",
  transcribing: "bg-blue-100 text-blue-700",
  analyzing: "bg-blue-100 text-blue-700",
  extracting: "bg-blue-100 text-blue-700",
  cropping: "bg-blue-100 text-blue-700",
  captioning: "bg-blue-100 text-blue-700",
  exporting: "bg-blue-100 text-blue-700",
  completed: "bg-green-100 text-green-700",
  failed: "bg-red-100 text-red-700",
  cancelled: "bg-gray-100 text-gray-500",
};

export default function DashboardPage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { user } = useAuth();
  const [projects, setProjects] = useState([]);
  const [recentJobs, setRecentJobs] = useState([]);
  const [creating, setCreating] = useState(searchParams.get("new") === "project");
  const [newName, setNewName] = useState("");

  // Quick create state
  const [quickUrl, setQuickUrl] = useState("");
  const [quickProject, setQuickProject] = useState("");
  const [quickSubmitting, setQuickSubmitting] = useState(false);

  // Project editing state
  const [editingProjectId, setEditingProjectId] = useState(null);
  const [editProjectName, setEditProjectName] = useState("");

  const activeTenantId = user?.active_tenant_id || null;
  const scopeLabel = user?.active_tenant?.name || "Personal";

  const fetchProjects = useCallback(async () => {
    const data = await listProjects({ tenantId: activeTenantId });
    setProjects(data.projects);
  }, [activeTenantId]);

  const fetchRecentJobs = useCallback(async () => {
    try {
      const data = await listJobs({ page: 1 });
      setRecentJobs((data.jobs || []).slice(0, 5));
    } catch {
      setRecentJobs([]);
    }
  }, []);

  useEffect(() => {
    fetchProjects();
    fetchRecentJobs();
  }, [fetchProjects, fetchRecentJobs]);

  // Consume the ?new=project hint from the ProjectSwitcher "+ New project" link.
  useEffect(() => {
    if (searchParams.get("new") === "project") {
      setCreating(true);
      const next = new URLSearchParams(searchParams);
      next.delete("new");
      setSearchParams(next, { replace: true });
    }
  }, [searchParams, setSearchParams]);

  const handleCreate = async (e) => {
    e.preventDefault();
    if (!newName.trim()) return;
    await createProject(newName.trim(), "");
    setNewName("");
    setCreating(false);
    fetchProjects();
  };

  const handleQuickCreate = async (e) => {
    e.preventDefault();
    if (!quickUrl.trim()) return;
    setQuickSubmitting(true);
    try {
      const data = await createJobFromURL(quickUrl.trim(), quickProject || null);
      navigate(`/jobs/${data.job_id}`);
    } catch {
      setQuickSubmitting(false);
    }
  };

  const handleRenameProject = async (projectId) => {
    if (!editProjectName.trim()) return;
    await updateProject(projectId, { name: editProjectName.trim() });
    setEditingProjectId(null);
    setEditProjectName("");
    fetchProjects();
  };

  const startEditingProject = (e, project) => {
    e.stopPropagation();
    setEditingProjectId(project.id);
    setEditProjectName(project.name);
  };

  return (
    <div className="min-h-screen bg-gray-50">
      <Navbar />
      <div className="max-w-5xl mx-auto px-4 py-8">
        <div className="flex items-center gap-3 mb-6">
          <h1 className="text-2xl font-bold text-gray-900">Dashboard</h1>
          <span className="text-sm bg-gray-100 text-gray-600 px-2.5 py-0.5 rounded-full">
            {scopeLabel}
          </span>
        </div>

        {/* Recent Jobs */}
        {recentJobs.length > 0 && (
          <section className="mb-8">
            <h2 className="text-lg font-semibold text-gray-900 mb-3">Recent Jobs</h2>
            <div className="space-y-2">
              {recentJobs.map((job) => (
                <div
                  key={job.id}
                  onClick={() => navigate(`/jobs/${job.id}`)}
                  className="bg-white border border-gray-200 rounded-lg px-4 py-3 flex items-center justify-between cursor-pointer hover:border-blue-300 hover:shadow-sm transition-all"
                >
                  <div className="flex items-center gap-3 min-w-0">
                    <span className={`text-xs font-medium px-2 py-0.5 rounded-full ${STATUS_COLORS[job.status] || "bg-gray-100 text-gray-600"}`}>
                      {statusLabel(job.status)}
                    </span>
                    <span className="text-sm text-gray-900 truncate">
                      {job.title || job.source_url || job.source_filename || job.id}
                    </span>
                    {job.project && (
                      <span className="text-xs text-gray-400 truncate">
                        {job.project.name}
                      </span>
                    )}
                  </div>
                  <span className="text-xs text-gray-400 whitespace-nowrap ml-4">
                    {timeAgo(job.created_at)}
                  </span>
                </div>
              ))}
            </div>
          </section>
        )}

        {/* Quick Create */}
        <section className="mb-8">
          <h2 className="text-lg font-semibold text-gray-900 mb-3">Quick Create</h2>
          <form
            onSubmit={handleQuickCreate}
            className="bg-white border border-gray-200 rounded-lg px-4 py-3 flex flex-wrap items-center gap-3"
          >
            <input
              type="url"
              value={quickUrl}
              onChange={(e) => setQuickUrl(e.target.value)}
              placeholder="Paste a YouTube URL..."
              className="flex-1 min-w-[240px] border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 placeholder-gray-400 focus:outline-none focus:border-blue-500"
              required
            />
            <select
              value={quickProject}
              onChange={(e) => setQuickProject(e.target.value)}
              className="border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-700 focus:outline-none focus:border-blue-500"
            >
              <option value="">No project</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </select>
            <button
              type="button"
              onClick={() => setCreating(true)}
              className="text-sm text-blue-600 hover:text-blue-700 px-2 py-2"
              title="Create a new project"
            >
              + New project
            </button>
            <button
              type="submit"
              disabled={quickSubmitting}
              className="bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white text-sm font-medium px-4 py-2 rounded-lg transition-colors"
            >
              {quickSubmitting ? "Creating..." : "Go"}
            </button>
          </form>
        </section>

        {/* Projects */}
        <section>
          <h2 className="text-lg font-semibold text-gray-900 mb-3">Projects</h2>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {projects.map((p) => (
              <div
                key={p.id}
                onClick={() => navigate(`/projects/${p.id}`)}
                className="bg-white border border-gray-200 rounded-lg p-5 cursor-pointer hover:border-blue-300 hover:shadow-md transition-all"
              >
                {editingProjectId === p.id ? (
                  <div onClick={(e) => e.stopPropagation()}>
                    <input
                      autoFocus
                      value={editProjectName}
                      onChange={(e) => setEditProjectName(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") {
                          handleRenameProject(p.id);
                        } else if (e.key === "Escape") {
                          setEditingProjectId(null);
                          setEditProjectName("");
                        }
                      }}
                      onBlur={() => {
                        if (editProjectName.trim()) {
                          handleRenameProject(p.id);
                        } else {
                          setEditingProjectId(null);
                          setEditProjectName("");
                        }
                      }}
                      className="w-full text-lg font-semibold border border-blue-500 rounded px-2 py-1 text-gray-900 focus:outline-none"
                      title="Press Enter to save, Esc to cancel"
                    />
                  </div>
                ) : (
                  <h3
                    onClick={(e) => startEditingProject(e, p)}
                    className="text-lg font-semibold text-gray-900 hover:text-gray-600 transition-colors"
                    title="Click to rename project"
                  >
                    {p.name}
                  </h3>
                )}
                <p className="text-sm text-gray-600 mt-1">
                  <span className="font-medium">{p.job_count || 0}</span> job{p.job_count !== 1 ? "s" : ""}
                </p>
                <p className="text-xs text-gray-400 mt-2">
                  {p.last_activity
                    ? `Active ${timeAgo(p.last_activity)}`
                    : `Created ${new Date(p.created_at).toLocaleDateString()}`}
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
        </section>
      </div>
    </div>
  );
}

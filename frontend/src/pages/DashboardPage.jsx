import { useState, useEffect, useCallback } from "react";
import { useNavigate } from "react-router-dom";
import Navbar from "../components/Navbar";
import Sidebar from "../components/Sidebar";
import UploadForm from "../components/UploadForm";
import JobCard from "../components/JobCard";
import TagFilter from "../components/TagFilter";
import {
  listJobs,
  listProjects,
  createProject,
  listTags,
} from "../api";

export default function DashboardPage() {
  const navigate = useNavigate();
  const [jobs, setJobs] = useState([]);
  const [projects, setProjects] = useState([]);
  const [tags, setTags] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [selectedProjectId, setSelectedProjectId] = useState(null);
  const [statusFilter, setStatusFilter] = useState(null);
  const [tagFilter, setTagFilter] = useState(null);

  const fetchProjects = useCallback(async () => {
    const data = await listProjects();
    setProjects(data.projects);
  }, []);

  const fetchTags = useCallback(async () => {
    const data = await listTags();
    setTags(data.tags);
  }, []);

  const fetchJobs = useCallback(async () => {
    const data = await listJobs({
      status: statusFilter,
      tagId: tagFilter,
      page,
    });
    setJobs(data.jobs);
    setTotal(data.total);
  }, [statusFilter, tagFilter, page]);

  useEffect(() => {
    fetchProjects();
    fetchTags();
  }, [fetchProjects, fetchTags]);

  // Auto-select project if only one exists
  useEffect(() => {
    if (projects.length === 1 && !selectedProjectId) {
      setSelectedProjectId(projects[0].id);
    }
  }, [projects, selectedProjectId]);

  useEffect(() => {
    fetchJobs();
  }, [fetchJobs]);

  const handleJobCreated = (id) => {
    navigate(`/jobs/${id}`);
  };

  const handleCreateProject = async (name) => {
    await createProject(name, "");
  };

  const totalPages = Math.ceil(total / 20);

  return (
    <div className="min-h-screen">
      <Navbar />
      <div className="max-w-7xl mx-auto px-4 py-6 flex gap-6">
        <Sidebar
          projects={projects}
          onCreateProject={handleCreateProject}
          onRefresh={fetchProjects}
        />

        <main className="flex-1 min-w-0">
          <div className="flex items-center gap-3 mb-4">
            <label className="text-sm text-gray-400">Project:</label>
            <select
              value={selectedProjectId || ""}
              onChange={(e) => setSelectedProjectId(e.target.value || null)}
              className="bg-gray-800 border border-gray-700 rounded-lg text-sm text-gray-300 px-3 py-1.5 focus:outline-none focus:border-blue-500"
            >
              <option value="">Select a project...</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
            {!selectedProjectId && projects.length === 0 && (
              <span className="text-xs text-gray-500">
                Create a project first using the sidebar
              </span>
            )}
          </div>
          <UploadForm
            onJobCreated={handleJobCreated}
            disabled={!selectedProjectId}
            projectId={selectedProjectId}
          />

          {/* Filters */}
          <div className="mt-6 flex flex-wrap items-center gap-3">
            <select
              value={statusFilter || ""}
              onChange={(e) => {
                setStatusFilter(e.target.value || null);
                setPage(1);
              }}
              className="bg-gray-800 border border-gray-700 rounded-lg text-sm text-gray-300 px-3 py-1.5 focus:outline-none"
            >
              <option value="">All statuses</option>
              <option value="complete">Complete</option>
              <option value="failed">Failed</option>
              <option value="queued">Queued</option>
            </select>

            <TagFilter
              tags={tags}
              selectedTagId={tagFilter}
              onSelect={(id) => {
                setTagFilter(id);
                setPage(1);
              }}
            />
          </div>

          {/* Job list */}
          <div className="mt-4 space-y-3">
            {jobs.map((job) => (
              <JobCard key={job.id} job={job} />
            ))}
            {jobs.length === 0 && (
              <p className="text-center text-gray-500 py-12">
                No jobs yet. Paste a YouTube URL or upload a video to get started.
              </p>
            )}
          </div>

          {/* Pagination */}
          {totalPages > 1 && (
            <div className="flex justify-center gap-2 mt-6">
              <button
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                disabled={page === 1}
                className="text-sm text-gray-400 hover:text-white disabled:text-gray-600 px-3 py-1"
              >
                Prev
              </button>
              <span className="text-sm text-gray-500 px-3 py-1">
                {page} / {totalPages}
              </span>
              <button
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                disabled={page === totalPages}
                className="text-sm text-gray-400 hover:text-white disabled:text-gray-600 px-3 py-1"
              >
                Next
              </button>
            </div>
          )}
        </main>
      </div>
    </div>
  );
}

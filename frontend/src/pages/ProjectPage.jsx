import { useState, useEffect, useCallback } from "react";
import { useParams, useNavigate } from "react-router-dom";
import Navbar from "../components/Navbar";
import UploadForm from "../components/UploadForm";
import JobCard from "../components/JobCard";
import {
  getProject,
  listJobs,
  updateProject,
  deleteProject,
} from "../api";

export default function ProjectPage() {
  const { projectId } = useParams();
  const navigate = useNavigate();
  const [project, setProject] = useState(null);
  const [jobs, setJobs] = useState([]);
  const [editing, setEditing] = useState(false);
  const [editName, setEditName] = useState("");

  const fetchProject = useCallback(async () => {
    const data = await getProject(projectId);
    setProject(data);
    setEditName(data.name);
  }, [projectId]);

  const fetchJobs = useCallback(async () => {
    const data = await listJobs({ projectId });
    setJobs(data.jobs);
  }, [projectId]);

  useEffect(() => {
    fetchProject();
    fetchJobs();
  }, [fetchProject, fetchJobs]);

  const handleRename = async (e) => {
    e.preventDefault();
    if (!editName.trim()) return;
    await updateProject(projectId, { name: editName.trim() });
    setEditing(false);
    fetchProject();
  };

  const handleDelete = async () => {
    if (!confirm("Delete this project? Jobs will be kept but unassigned.")) return;
    await deleteProject(projectId);
    navigate("/");
  };

  const handleJobCreated = (id) => {
    navigate(`/jobs/${id}`);
  };

  if (!project) {
    return (
      <div className="min-h-screen">
        <Navbar />
        <div className="max-w-4xl mx-auto px-4 py-8">
          <p className="text-gray-500">Loading...</p>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen">
      <Navbar />
      <div className="max-w-4xl mx-auto px-4 py-8">
        <div className="flex items-center justify-between mb-6">
          {editing ? (
            <form onSubmit={handleRename} className="flex gap-2">
              <input
                autoFocus
                value={editName}
                onChange={(e) => setEditName(e.target.value)}
                className="bg-gray-800 border border-gray-700 rounded-lg px-3 py-1 text-white focus:outline-none focus:border-blue-500"
                onKeyDown={(e) => e.key === "Escape" && setEditing(false)}
              />
              <button
                type="submit"
                className="text-sm text-blue-400 hover:text-blue-300"
              >
                Save
              </button>
            </form>
          ) : (
            <h1
              className="text-2xl font-bold text-white cursor-pointer hover:text-gray-300"
              onClick={() => setEditing(true)}
              title="Click to rename"
            >
              {project.name}
            </h1>
          )}
          <button
            onClick={handleDelete}
            className="text-sm text-red-400 hover:text-red-300"
          >
            Delete project
          </button>
        </div>

        <UploadForm
          onJobCreated={handleJobCreated}
          disabled={false}
          projectId={projectId}
        />

        <div className="mt-6 space-y-3">
          {jobs.map((job) => (
            <JobCard key={job.id} job={job} />
          ))}
          {jobs.length === 0 && (
            <p className="text-center text-gray-500 py-12">
              No jobs in this project yet.
            </p>
          )}
        </div>
      </div>
    </div>
  );
}

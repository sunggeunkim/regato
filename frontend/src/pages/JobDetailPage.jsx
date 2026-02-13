import { useState, useEffect, useCallback } from "react";
import { useParams, Link, useNavigate } from "react-router-dom";
import Navbar from "../components/Navbar";
import JobProgress from "../components/JobProgress";
import ClipList from "../components/ClipList";
import TagManager from "../components/TagManager";
import { useSSE } from "../hooks/useSSE";
import {
  getJob,
  listTags,
  listProjects,
  addTagToJob,
  removeTagFromJob,
  createTag,
  retryJob,
  updateJob,
  deleteJob,
  cancelJob,
} from "../api";

export default function JobDetailPage() {
  const { jobId } = useParams();
  const navigate = useNavigate();
  const [job, setJob] = useState(null);
  const [allTags, setAllTags] = useState([]);
  const [allProjects, setAllProjects] = useState([]);
  const { progress, clips, status: sseStatus, error } = useSSE(jobId);

  const fetchJob = useCallback(async () => {
    const data = await getJob(jobId);
    setJob(data);
  }, [jobId]);

  const fetchTags = useCallback(async () => {
    const data = await listTags();
    setAllTags(data.tags);
  }, []);

  const fetchProjects = useCallback(async () => {
    const data = await listProjects();
    setAllProjects(data.projects);
  }, []);

  useEffect(() => {
    fetchJob();
    fetchTags();
    fetchProjects();
  }, [fetchJob, fetchTags, fetchProjects]);

  // Refetch job when SSE says complete
  useEffect(() => {
    if (sseStatus === "complete") {
      fetchJob();
    }
  }, [sseStatus, fetchJob]);

  const isRunning = job && !["complete", "failed", "cancelled"].includes(job.status);
  const isComplete = job?.status === "complete";
  const isFailed = job?.status === "failed";
  const isCancelled = job?.status === "cancelled";

  const handleAddTag = async (tagId) => {
    await addTagToJob(jobId, tagId);
    fetchJob();
  };

  const handleRemoveTag = async (tagId) => {
    await removeTagFromJob(jobId, tagId);
    fetchJob();
  };

  const [cancelling, setCancelling] = useState(false);
  const [retrying, setRetrying] = useState(false);

  const handleCancel = async () => {
    setCancelling(true);
    await cancelJob(jobId);
    await fetchJob();
    setCancelling(false);
  };

  const handleRetry = async () => {
    setRetrying(true);
    await retryJob(jobId);
    await fetchJob();
    setRetrying(false);
  };

  const handleDelete = async () => {
    if (!confirm("Delete this job and all its clips?")) return;
    await deleteJob(jobId);
    navigate("/");
  };

  const handleChangeProject = async (projectId) => {
    await updateJob(jobId, { project_id: projectId });
    fetchJob();
  };

  const handleCreateTag = async (name) => {
    const tag = await createTag(name, "#3b82f6");
    await addTagToJob(jobId, tag.id);
    fetchTags();
    fetchJob();
  };

  if (!job) {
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
        <Link to="/" className="text-sm text-gray-500 hover:text-gray-300 mb-4 inline-block">
          &larr; Back to Dashboard
        </Link>

        <div className="flex items-start justify-between mb-4">
          <div>
            <h1 className="text-xl font-bold text-white">
              {job.source_type === "youtube"
                ? job.source_url
                : job.source_filename || "Uploaded video"}
            </h1>
            <div className="flex items-center gap-2 text-sm text-gray-500 mt-1">
              <span>{new Date(job.created_at).toLocaleString()}</span>
              <span>&middot;</span>
              <select
                value={job.project?.id || ""}
                onChange={(e) => handleChangeProject(e.target.value)}
                className="bg-gray-800 border border-gray-700 rounded text-xs text-gray-300 px-2 py-0.5 focus:outline-none focus:border-blue-500"
              >
                {!job.project && <option value="">No project</option>}
                {allProjects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <div className="flex items-center gap-3">
            {isRunning && (
              <button
                onClick={handleCancel}
                disabled={cancelling}
                className="text-sm text-yellow-400 hover:text-yellow-300 disabled:opacity-50"
              >
                {cancelling ? "Cancelling..." : "Cancel job"}
              </button>
            )}
            {(isComplete || isFailed || isCancelled) && (
              <button
                onClick={handleDelete}
                className="text-sm text-red-400 hover:text-red-300"
              >
                Delete job
              </button>
            )}
          </div>
        </div>

        {/* Tags */}
        <div className="mb-6">
          <TagManager
            jobId={jobId}
            jobTags={job.tags || []}
            allTags={allTags}
            onAdd={handleAddTag}
            onRemove={handleRemoveTag}
            onCreate={handleCreateTag}
          />
        </div>

        {/* Progress */}
        {(isRunning || sseStatus === "running") && (
          <JobProgress progress={progress} />
        )}

        {/* Cancelled */}
        {isCancelled && (
          <div className="mt-6 p-4 bg-yellow-900/50 border border-yellow-700 rounded-lg text-yellow-200">
            <p className="font-semibold">Cancelled</p>
            <p className="text-sm mt-1">This job was cancelled.</p>
            <button
              onClick={handleRetry}
              disabled={retrying}
              className="mt-3 px-4 py-2 bg-yellow-600 hover:bg-yellow-500 disabled:opacity-50 text-white text-sm font-medium rounded-lg transition-colors"
            >
              {retrying ? "Retrying..." : "Retry"}
            </button>
          </div>
        )}

        {/* Error */}
        {(isFailed || sseStatus === "error") && (
          <div className="mt-6 p-4 bg-red-900/50 border border-red-700 rounded-lg text-red-200">
            <p className="font-semibold">Error</p>
            <p className="text-sm mt-1">{job.error || error}</p>
            <button
              onClick={handleRetry}
              disabled={retrying}
              className="mt-3 px-4 py-2 bg-red-600 hover:bg-red-500 disabled:opacity-50 text-white text-sm font-medium rounded-lg transition-colors"
            >
              {retrying ? "Retrying..." : "Retry"}
            </button>
          </div>
        )}

        {/* Clips */}
        {isComplete && job.clips.length > 0 && (
          <ClipList clips={job.clips} jobId={jobId} />
        )}
      </div>
    </div>
  );
}

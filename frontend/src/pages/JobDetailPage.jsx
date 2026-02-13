import { useState, useEffect, useCallback } from "react";
import { useParams, Link } from "react-router-dom";
import Navbar from "../components/Navbar";
import JobProgress from "../components/JobProgress";
import ClipList from "../components/ClipList";
import TagManager from "../components/TagManager";
import { useSSE } from "../hooks/useSSE";
import {
  getJob,
  listTags,
  addTagToJob,
  removeTagFromJob,
  createTag,
  retryJob,
} from "../api";

export default function JobDetailPage() {
  const { jobId } = useParams();
  const [job, setJob] = useState(null);
  const [allTags, setAllTags] = useState([]);
  const { progress, clips, status: sseStatus, error } = useSSE(jobId);

  const fetchJob = useCallback(async () => {
    const data = await getJob(jobId);
    setJob(data);
  }, [jobId]);

  const fetchTags = useCallback(async () => {
    const data = await listTags();
    setAllTags(data.tags);
  }, []);

  useEffect(() => {
    fetchJob();
    fetchTags();
  }, [fetchJob, fetchTags]);

  // Refetch job when SSE says complete
  useEffect(() => {
    if (sseStatus === "complete") {
      fetchJob();
    }
  }, [sseStatus, fetchJob]);

  const isRunning = job && !["complete", "failed"].includes(job.status);
  const isComplete = job?.status === "complete";
  const isFailed = job?.status === "failed";

  const handleAddTag = async (tagId) => {
    await addTagToJob(jobId, tagId);
    fetchJob();
  };

  const handleRemoveTag = async (tagId) => {
    await removeTagFromJob(jobId, tagId);
    fetchJob();
  };

  const [retrying, setRetrying] = useState(false);

  const handleRetry = async () => {
    setRetrying(true);
    await retryJob(jobId);
    await fetchJob();
    setRetrying(false);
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
            <p className="text-sm text-gray-500 mt-1">
              {new Date(job.created_at).toLocaleString()}
              {job.project && (
                <span>
                  {" "}
                  &middot;{" "}
                  <Link
                    to={`/projects/${job.project.id}`}
                    className="text-blue-400 hover:text-blue-300"
                  >
                    {job.project.name}
                  </Link>
                </span>
              )}
            </p>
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

import { useState, useEffect, useCallback } from "react";
import { useParams, useNavigate } from "react-router-dom";
import Navbar from "../components/Navbar";
import UploadForm from "../components/UploadForm";
import AudioManager from "../components/AudioManager";
import OverlayManager from "../components/OverlayManager";
import TemplateManager from "../components/TemplateManager";
import WatermarkManager from "../components/WatermarkManager";
import TeamManager from "../components/TeamManager";
import BatchUpload from "../components/BatchUpload";
import JobCard from "../components/JobCard";
import {
  getProject,
  listJobs,
  updateProject,
  deleteProject,
  getWebhook,
  setWebhook,
  deleteWebhook,
} from "../api";

export default function ProjectPage() {
  const { projectId } = useParams();
  const navigate = useNavigate();
  const [project, setProject] = useState(null);
  const [jobs, setJobs] = useState([]);
  const [editing, setEditing] = useState(false);
  const [editName, setEditName] = useState("");
  const [webhookUrl, setWebhookUrl] = useState("");
  const [webhookSaved, setWebhookSaved] = useState(false);
  const [showBatch, setShowBatch] = useState(false);

  const fetchProject = useCallback(async () => {
    const data = await getProject(projectId);
    setProject(data);
    setEditName(data.name);
  }, [projectId]);

  const fetchJobs = useCallback(async () => {
    const data = await listJobs({ projectId });
    setJobs(data.jobs);
  }, [projectId]);

  const fetchWebhook = useCallback(async () => {
    try {
      const data = await getWebhook(projectId);
      if (data.webhook) setWebhookUrl(data.webhook.url);
    } catch {}
  }, [projectId]);

  useEffect(() => {
    fetchProject();
    fetchJobs();
    fetchWebhook();
  }, [fetchProject, fetchJobs, fetchWebhook]);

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

  const handleSaveWebhook = async () => {
    if (webhookUrl.trim()) {
      await setWebhook(projectId, webhookUrl.trim());
    } else {
      await deleteWebhook(projectId);
    }
    setWebhookSaved(true);
    setTimeout(() => setWebhookSaved(false), 2000);
  };

  if (!project) {
    return (
      <div className="min-h-screen bg-gray-50">
        <Navbar />
        <div className="max-w-4xl mx-auto px-4 py-8">
          <p className="text-gray-400">Loading...</p>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-gray-50">
      <Navbar />
      <div className="max-w-4xl mx-auto px-4 py-8">
        <div className="flex items-center justify-between mb-6">
          {editing ? (
            <form onSubmit={handleRename} className="flex gap-2">
              <input
                autoFocus
                value={editName}
                onChange={(e) => setEditName(e.target.value)}
                className="bg-white border border-gray-300 rounded-lg px-3 py-1 text-gray-900 focus:outline-none focus:border-blue-500"
                onKeyDown={(e) => e.key === "Escape" && setEditing(false)}
              />
              <button
                type="submit"
                className="text-sm text-blue-600 hover:text-blue-700"
              >
                Save
              </button>
            </form>
          ) : (
            <h1
              className="text-2xl font-bold text-gray-900 cursor-pointer hover:text-gray-600"
              onClick={() => setEditing(true)}
              title="Click to rename"
            >
              {project.name}
            </h1>
          )}
          <div className="flex items-center gap-3">
            <button
              onClick={() => setShowBatch(!showBatch)}
              className="text-sm text-blue-600 hover:text-blue-700"
            >
              {showBatch ? "Single upload" : "Batch upload"}
            </button>
            <button
              onClick={handleDelete}
              className="text-sm text-red-500 hover:text-red-600"
            >
              Delete project
            </button>
          </div>
        </div>

        {showBatch ? (
          <BatchUpload projectId={projectId} onJobsCreated={(ids) => { fetchJobs(); if (ids[0]) navigate(`/jobs/${ids[0]}`); }} />
        ) : (
          <UploadForm
            onJobCreated={handleJobCreated}
            disabled={false}
            projectId={projectId}
          />
        )}

        <div className="mt-6 grid grid-cols-1 md:grid-cols-2 gap-4">
          <AudioManager projectId={projectId} />
          <OverlayManager projectId={projectId} />
          <TemplateManager projectId={projectId} />
          <WatermarkManager projectId={projectId} />
        </div>

        {/* Webhook config */}
        <div className="mt-4 border border-gray-200 rounded-lg p-4">
          <h3 className="text-sm font-semibold text-gray-700 mb-2">Webhook Notification</h3>
          <div className="flex gap-2">
            <input
              value={webhookUrl}
              onChange={(e) => setWebhookUrl(e.target.value)}
              placeholder="https://your-webhook-url.com/callback"
              className="flex-1 text-sm bg-white border border-gray-300 rounded px-2 py-1 text-gray-900 focus:outline-none focus:border-blue-500"
            />
            <button
              onClick={handleSaveWebhook}
              className="text-sm bg-blue-600 text-white px-3 py-1 rounded hover:bg-blue-700"
            >
              {webhookSaved ? "Saved!" : "Save"}
            </button>
          </div>
          <p className="text-xs text-gray-400 mt-1">Receive a POST notification when jobs complete</p>
        </div>

        {/* Team management */}
        <div className="mt-4">
          <TeamManager projectId={projectId} />
        </div>

        <div className="mt-6 space-y-3">
          {jobs.map((job) => (
            <JobCard key={job.id} job={job} />
          ))}
          {jobs.length === 0 && (
            <p className="text-center text-gray-400 py-12">
              No jobs in this project yet.
            </p>
          )}
        </div>
      </div>
    </div>
  );
}

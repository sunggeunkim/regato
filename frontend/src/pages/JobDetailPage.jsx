import { useState, useEffect, useCallback } from "react";
import { useParams, Link, useNavigate } from "react-router-dom";
import Navbar from "../components/Navbar";
import JobProgress from "../components/JobProgress";
import ClipList from "../components/ClipList";
import ClipCard from "../components/ClipCard";
import { pinLinkedClip } from "../clipLink";
import TagManager from "../components/TagManager";
import TranscriptViewer from "../components/TranscriptViewer";
import TranslationPanel from "../components/TranslationPanel";
import { statusLabel } from "../jobStatus";
import SceneViewer from "../components/SceneViewer";
import PromptEditor from "../components/PromptEditor";
import { useSSE } from "../hooks/useSSE";
import {
  getJob,
  listTags,
  listProjects,
  addTagToJob,
  removeTagFromJob,
  createTag,
  retryJob,
  listAnalysisModels,
  listCaptionLanguages,
  updateJob,
  deleteJob,
  cancelJob,
  getJobPromptDetails,
} from "../api";
import { analyses, pickerStartsOn } from "../analysisModel";

const STATUS_TO_STEP = {
  downloading: "download",
  waiting_for_gpu: "transcribe",
  transcribing: "transcribe",
  analyzing: "analyze",
  extracting: "extract",
  cropping: "crop",
  captioning: "caption",
  merging: "merging",
  exporting: "export",
};

function formatStageName(stage) {
  const words = stage.replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function formatStageSeconds(seconds) {
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const whole = Math.round(seconds);
  return `${Math.floor(whole / 60)}m ${whole % 60}s`;
}

export default function JobDetailPage() {
  // `clipId` is set when the page was opened from a clip link,
  // `/jobs/:jobId/clips/:clipId`.
  const { jobId, clipId } = useParams();
  const navigate = useNavigate();
  const [job, setJob] = useState(null);
  // Owned here rather than by the clip list, because a pinned clip is drawn
  // outside that list and is still part of the same selection.
  const [selectedIndices, setSelectedIndices] = useState(new Set());
  const [linkNoticeDismissed, setLinkNoticeDismissed] = useState(false);

  useEffect(() => {
    setLinkNoticeDismissed(false);
  }, [clipId]);
  const [allTags, setAllTags] = useState([]);
  const [allProjects, setAllProjects] = useState([]);
  const [showTranscript, setShowTranscript] = useState(false);
  const [showScenes, setShowScenes] = useState(false);
  const [currentTime, setCurrentTime] = useState(Date.now());
  const [promptDetails, setPromptDetails] = useState(null);
  const { progress, clips, status: sseStatus, error, stepTimes, jobStartTime, videoDuration } = useSSE(jobId, job);

  const fetchJob = useCallback(async () => {
    const data = await getJob(jobId);
    setJob(data);
  }, [jobId]);

  const fetchTags = useCallback(async () => {
    const data = await listTags();
    setAllTags(data.tags);
  }, []);

  const fetchProjects = useCallback(async () => {
    const data = await listProjects({ scope: "all" });
    setAllProjects(data.projects);
  }, []);

  const fetchPromptDetails = useCallback(async () => {
    try {
      const data = await getJobPromptDetails(jobId);
      setPromptDetails(data);
    } catch (err) {
      console.error("Failed to load prompt details:", err);
    }
  }, [jobId]);

  useEffect(() => {
    fetchJob();
    fetchTags();
    fetchProjects();
  }, [fetchJob, fetchTags, fetchProjects]);

  useEffect(() => {
    if (job && analyses(job.mode)) {
      fetchPromptDetails();
    }
  }, [job?.id, job?.mode, fetchPromptDetails]);

  useEffect(() => {
    if (sseStatus === "complete") fetchJob();
  }, [sseStatus, fetchJob]);

  const isRunning = job && !["complete", "failed", "cancelled"].includes(job.status);

  // Update current time every second for running jobs
  useEffect(() => {
    if (!isRunning) return;

    const interval = setInterval(() => {
      setCurrentTime(Date.now());
    }, 1000);

    return () => clearInterval(interval);
  }, [isRunning]);
  const isComplete = job?.status === "complete";
  const isFailed = job?.status === "failed";
  const isCancelled = job?.status === "cancelled";
  // Show retry option for jobs in intermediate states (they can retry if stuck)
  const capitalise = (text) => text.charAt(0).toUpperCase() + text.slice(1);
  const intermediateStates = ["downloading", "waiting_for_gpu", "transcribing", "analyzing", "extracting", "cropping", "captioning", "exporting"];
  const canRetryIntermediate = job && intermediateStates.includes(job.status);

  const effectiveProgress = progress || (isRunning && STATUS_TO_STEP[job.status]
    ? { step: STATUS_TO_STEP[job.status], percent: job.progress_percent || 0, message: job.progress_message || `${capitalise(statusLabel(job.status))}...` }
    : null);

  // Calculate elapsed time from database timestamps
  let elapsedMs = null;
  if (job?.started_at && job?.finished_at) {
    // Job is complete - use total duration from database
    elapsedMs = new Date(job.finished_at) - new Date(job.started_at);
  } else if (job?.started_at && isRunning) {
    // Job is running - calculate live elapsed time (updates every second)
    elapsedMs = currentTime - new Date(job.started_at).getTime();
  }

  const handleAddTag = async (tagId) => { await addTagToJob(jobId, tagId); fetchJob(); };
  const handleRemoveTag = async (tagId) => { await removeTagFromJob(jobId, tagId); fetchJob(); };

  const [cancelling, setCancelling] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [retryError, setRetryError] = useState(null);
  // Offered on any finished job, never only when the failure looks like it was
  // about the model. Deciding that would mean reading the wording of the error
  // text, which would turn an error message into an interface.
  const [analysisModels, setAnalysisModels] = useState([]);
  const [captionLanguages, setCaptionLanguages] = useState([]);
  const [rerunModel, setRerunModel] = useState("");

  const [catalogueDefault, setCatalogueDefault] = useState("");

  useEffect(() => {
    listAnalysisModels()
      .then((data) => {
        setAnalysisModels(data.models || []);
        setCatalogueDefault(data.default || "");
      })
      .catch(() => {});
    listCaptionLanguages()
      .then((data) => setCaptionLanguages(data.languages || []))
      .catch(() => {});
  }, []);

  // Re-seeded whenever either half arrives, because the job and the catalogue
  // are fetched separately and either can land first.
  useEffect(() => {
    setRerunModel(
      pickerStartsOn(job?.analysis_model, analysisModels, catalogueDefault),
    );
  }, [job?.analysis_model, analysisModels, catalogueDefault]);

  const handleCancel = async () => { setCancelling(true); await cancelJob(jobId); await fetchJob(); setCancelling(false); };
  const handleRetry = async (analysisModel = null) => {
    setRetrying(true);
    setRetryError(null);
    try {
      await retryJob(jobId, analysisModel);
      await fetchJob();
    } catch (err) {
      setRetryError(err.message);
    } finally {
      setRetrying(false);
    }
  };
  const handleDelete = async () => { if (!confirm("Delete this job and all its clips?")) return; await deleteJob(jobId); navigate("/"); };
  const handleChangeProject = async (projectId) => { await updateJob(jobId, { project_id: projectId }); fetchJob(); };
  const handleCreateTag = async (name) => { const tag = await createTag(name, "#3b82f6"); await addTagToJob(jobId, tag.id); fetchTags(); fetchJob(); };

  if (!job) {
    return (
      <div className="min-h-screen bg-gray-50">
        <Navbar />
        <div className="max-w-4xl mx-auto px-4 py-8">
          <p className="text-gray-400">Loading...</p>
        </div>
      </div>
    );
  }

  // Clips are only shown on a complete job, so a link into a job that is
  // running, failed or cancelled has nothing to pin - a retry or re-run has
  // cleared every clip and made new ones under new ids.
  const { pinned: pinnedClip, rest: listedClips, missing: linkedClipMissing } =
    pinLinkedClip(isComplete ? job.clips : [], clipId);
  const toggleSelect = (index) => {
    setSelectedIndices((prev) => {
      const next = new Set(prev);
      if (next.has(index)) next.delete(index);
      else next.add(index);
      return next;
    });
  };
  // Replace rather than push, so unpinning leaves no extra step behind Back.
  const unpin = () => navigate(`/jobs/${jobId}`, { replace: true });

  const modeLabel = job.mode === "manual" ? "Manual" : job.mode === "scene" ? "Scene" : job.mode === "story" ? "Story" : "AI";
  const modeStyle = job.mode === "manual" ? "bg-orange-100 text-orange-700" : job.mode === "scene" ? "bg-teal-100 text-teal-700" : job.mode === "story" ? "bg-purple-100 text-purple-700" : "bg-blue-100 text-blue-700";

  return (
    <div className="min-h-screen bg-gray-50">
      <Navbar />
      <div className="max-w-4xl mx-auto px-4 py-8">
        <Link to="/" className="text-sm text-gray-400 hover:text-gray-700 mb-4 inline-block">&larr; Back to Dashboard</Link>

        {linkedClipMissing && !linkNoticeDismissed && (
          <div
            role="status"
            className="mb-6 p-3 bg-amber-50 border border-amber-200 rounded-lg text-amber-800 flex items-start justify-between gap-3"
          >
            <p className="text-sm">This clip no longer exists; showing the rest of the job.</p>
            <button
              type="button"
              onClick={() => setLinkNoticeDismissed(true)}
              aria-label="Dismiss"
              className="text-amber-700 hover:text-amber-900 leading-none"
            >
              &times;
            </button>
          </div>
        )}

        {pinnedClip && (
          <section aria-label="Linked clip" className="mb-8 p-3 border-2 border-blue-500 bg-blue-50 rounded-xl">
            <div className="flex items-center justify-between mb-2">
              <span className="text-xs font-semibold uppercase tracking-wide text-blue-700">Linked clip</span>
              <button
                type="button"
                onClick={unpin}
                className="text-sm text-gray-500 hover:text-gray-800"
              >
                Show in list &times;
              </button>
            </div>
            <ClipCard
              clip={pinnedClip}
              jobId={jobId}
              selectable={job.clips.length > 1}
              selected={selectedIndices.has(pinnedClip.index)}
              onToggleSelect={() => toggleSelect(pinnedClip.index)}
              onClipUpdated={fetchJob}
              showCopyLink
            />
          </section>
        )}

        <div className="flex items-start justify-between mb-4">
          <div>
            <h1 className="text-xl font-bold text-gray-900">
              {job.title || (job.source_type === "youtube" ? job.source_url : job.source_filename || "Uploaded video")}
            </h1>
            <div className="flex items-center gap-2 text-sm text-gray-400 mt-1">
              {job.title && job.source_url && (
                <>
                  <a href={job.source_url} target="_blank" rel="noopener noreferrer" className="hover:text-blue-500 truncate max-w-xs">{job.source_url}</a>
                  <span>&middot;</span>
                </>
              )}
              <span>{new Date(job.created_at).toLocaleString()}</span>
              <span>&middot;</span>
              <span className={`px-2 py-0.5 rounded-full text-xs ${modeStyle}`}>{modeLabel}</span>
              {job.prompt_version && (
                <>
                  <span>&middot;</span>
                  <span className="text-xs">Prompt v{job.prompt_version.version} ({job.prompt_version.min_clip_duration}-{job.prompt_version.max_clip_duration}s)</span>
                </>
              )}
              {job.analysis_model && (
                <>
                  <span>&middot;</span>
                  {/* The recorded id, not a label looked up in the catalogue:
                      a job may name a model that is no longer offered, and
                      that is still what analysed it. */}
                  <span className="text-xs">
                    Analysed with{" "}
                    {analysisModels.find((m) => m.id === job.analysis_model)?.label
                      || job.analysis_model}
                  </span>
                </>
              )}
              {job.caption_language && (
                <>
                  <span>&middot;</span>
                  <span className="text-xs">
                    Captions in{" "}
                    {captionLanguages.find((lang) => lang.id === job.caption_language)?.label
                      || job.caption_language}
                  </span>
                </>
              )}
              {job.user_prompt && (
                <>
                  <span>&middot;</span>
                  <span className="text-xs text-indigo-600" title={job.user_prompt}>Custom instructions</span>
                </>
              )}
              {job.force_transcribe && (
                <>
                  <span>&middot;</span>
                  <span
                    className="text-xs text-amber-700"
                    title="This job transcribes from scratch every time it runs, retries included, and replaces the transcript stored for this video. Corrections made to its transcript will be overwritten."
                  >
                    Transcribes from scratch
                  </span>
                </>
              )}
              <span>&middot;</span>
              <select value={job.project?.id || ""} onChange={(e) => handleChangeProject(e.target.value)} className="bg-white border border-gray-300 rounded text-xs text-gray-600 px-2 py-0.5 focus:outline-none focus:border-blue-500">
                {!job.project && <option value="">No project</option>}
                {allProjects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
            </div>
          </div>
          <div className="flex items-center gap-3">
            {isRunning && (
              <>
                <button onClick={handleCancel} disabled={cancelling} className="text-sm text-yellow-600 hover:text-yellow-700 disabled:opacity-50">
                  {cancelling ? "Cancelling..." : "Cancel job"}
                </button>
                {canRetryIntermediate && (
                  <button onClick={() => handleRetry()} disabled={retrying} className="text-sm text-orange-600 hover:text-orange-700 disabled:opacity-50" title="Retry if job is stuck">
                    {retrying ? "Retrying..." : "Retry"}
                  </button>
                )}
              </>
            )}
            {(isComplete || isFailed || isCancelled) && (
              <>
                <button onClick={() => handleRetry()} disabled={retrying} className="text-sm text-blue-600 hover:text-blue-700 disabled:opacity-50">
                  {retrying ? "Retrying..." : "Retry"}
                </button>
                <button onClick={handleDelete} className="text-sm text-red-500 hover:text-red-600">Delete job</button>
              </>
            )}
          </div>
        </div>

        {retryError && (
          <div
            role="alert"
            className="mb-6 p-3 bg-amber-50 border border-amber-200 rounded-lg text-amber-800"
          >
            <p className="text-sm">{retryError}</p>
          </div>
        )}

        {(isComplete || isFailed || isCancelled) && analyses(job.mode) && analysisModels.length > 0 && (
          <div className="mb-6 border border-gray-200 rounded-lg p-4">
            <p className="text-sm font-medium text-gray-900">Try a different AI model for analysis</p>
            <p className="text-xs text-gray-500 mt-1">
              Re-runs this job from the analysis step. The video and its transcript
              are already here, so nothing is downloaded or transcribed again.
            </p>
            <div className="flex items-center gap-3 mt-3">
              <select
                value={rerunModel}
                onChange={(e) => setRerunModel(e.target.value)}
                disabled={retrying}
                aria-label="AI model for analysis"
                className="bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 focus:outline-none focus:border-blue-500 disabled:opacity-50"
              >
                {analysisModels.map((m) => (
                  <option key={m.id} value={m.id}>{m.label}</option>
                ))}
              </select>
              <button
                onClick={() => handleRetry(rerunModel)}
                disabled={retrying || !rerunModel}
                className="px-4 py-2 bg-blue-600 hover:bg-blue-500 disabled:opacity-50 text-white text-sm font-medium rounded-lg transition-colors"
              >
                {retrying ? "Starting..." : "Re-run with this model"}
              </button>
            </div>
            {analysisModels.find((m) => m.id === rerunModel) && (
              <p className="text-xs text-gray-400 mt-2">
                <span className="font-mono">{rerunModel}</span>{" "}
                - {analysisModels.find((m) => m.id === rerunModel).blurb}
              </p>
            )}
          </div>
        )}

        <div className="mb-6">
          <TagManager jobId={jobId} jobTags={job.tags || []} allTags={allTags} onAdd={handleAddTag} onRemove={handleRemoveTag} onCreate={handleCreateTag} />
        </div>

        {job.user_prompt && (
          <div className="mb-6 p-3 bg-indigo-50 border border-indigo-100 rounded-lg">
            <p className="text-xs font-medium text-indigo-700 mb-1">Custom instructions</p>
            <p className="text-sm text-indigo-900">{job.user_prompt}</p>
          </div>
        )}

        {/* Prompt Editor */}
        {(isComplete || isFailed || isCancelled) &&
         analyses(job.mode) &&
         promptDetails && (
          <PromptEditor
            jobId={jobId}
            initialPrompt={promptDetails}
            onRetryStarted={(newJobId) => navigate(`/jobs/${newJobId}`)}
          />
        )}

        {isRunning && sseStatus === "running" && (
          <JobProgress
            progress={effectiveProgress}
            stepTimes={stepTimes}
            jobStartTime={jobStartTime}
            elapsedMs={elapsedMs}
            videoDuration={videoDuration}
          />
        )}

        {Object.keys(job?.stage_timings || {}).length > 0 && !isRunning && (
          <div className="mt-6 p-4 bg-gray-50 border border-gray-200 rounded-lg">
            <p className="font-semibold text-gray-700 text-sm">Time per stage</p>
            <div className="mt-2 space-y-1">
              {Object.entries(job.stage_timings).map(([stage, seconds]) => (
                <div key={stage} className="flex justify-between text-sm text-gray-600">
                  <span>{formatStageName(stage)}</span>
                  <span className="font-mono">{formatStageSeconds(seconds)}</span>
                </div>
              ))}
            </div>
          </div>
        )}

        {isCancelled && (
          <div className="mt-6 p-4 bg-yellow-50 border border-yellow-200 rounded-lg text-yellow-800">
            <p className="font-semibold">Cancelled</p>
            <p className="text-sm mt-1">This job was cancelled.</p>
            <button onClick={() => handleRetry()} disabled={retrying} className="mt-3 px-4 py-2 bg-yellow-600 hover:bg-yellow-500 disabled:opacity-50 text-white text-sm font-medium rounded-lg transition-colors">
              {retrying ? "Retrying..." : "Retry"}
            </button>
          </div>
        )}

        {(isFailed || sseStatus === "error") && (
          <div className="mt-6 p-4 bg-red-50 border border-red-200 rounded-lg text-red-800">
            <p className="font-semibold">Error</p>
            <p className="text-sm mt-1">{job.error || error}</p>
            <button onClick={() => handleRetry()} disabled={retrying} className="mt-3 px-4 py-2 bg-red-600 hover:bg-red-500 disabled:opacity-50 text-white text-sm font-medium rounded-lg transition-colors">
              {retrying ? "Retrying..." : "Retry"}
            </button>
          </div>
        )}

        {/* Clips */}
        {isComplete && job.clips.length > 0 && (
          <ClipList
            clips={job.clips}
            listedClips={listedClips}
            jobId={jobId}
            onClipUpdated={fetchJob}
            selectedIndices={selectedIndices}
            onSelectionChange={setSelectedIndices}
          />
        )}

        {/* Scene Detection */}
        {isComplete && (
          <div className="mt-6">
            <button onClick={() => setShowScenes(!showScenes)} className="text-sm text-teal-600 hover:text-teal-700 mb-2">
              {showScenes ? "Hide scenes" : "View scenes"}
              {job.scene_data && <span className="text-gray-400 ml-1">({(typeof job.scene_data === "string" ? JSON.parse(job.scene_data) : job.scene_data).length} detected)</span>}
            </button>
            {showScenes && (
              <div className="border border-gray-200 rounded-lg p-4">
                <SceneViewer jobId={jobId} />
              </div>
            )}
          </div>
        )}

        {/* Transcript & Translation */}
        {isComplete && (
          <div className="mt-6 space-y-4">
            <button onClick={() => setShowTranscript(!showTranscript)} className="text-sm text-blue-600 hover:text-blue-700">
              {showTranscript ? "Hide transcript" : "View transcript"}
            </button>
            {showTranscript && (
              <>
                <TranscriptViewer jobId={jobId} clips={job.clips} editable={true} />
                <TranslationPanel jobId={jobId} />
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

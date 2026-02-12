import { useState } from "react";
import UploadForm from "./components/UploadForm";
import JobProgress from "./components/JobProgress";
import ClipList from "./components/ClipList";
import { useSSE } from "./hooks/useSSE";
import { getJob } from "./api";

export default function App() {
  const [jobId, setJobId] = useState(null);
  const [jobClips, setJobClips] = useState([]);
  const { progress, clips, status, error } = useSSE(jobId);

  const handleJobCreated = (id) => {
    setJobId(id);
    setJobClips([]);
  };

  // When a clip is ready via SSE, fetch the full job to get clip details
  const handleFetchClips = async () => {
    if (!jobId) return;
    const job = await getJob(jobId);
    setJobClips(job.clips || []);
  };

  // Fetch clips when status changes to complete
  if (status === "complete" && jobClips.length === 0 && clips.length > 0) {
    handleFetchClips();
  }

  return (
    <div className="max-w-4xl mx-auto px-4 py-8">
      <header className="text-center mb-10">
        <h1 className="text-4xl font-bold text-white mb-2">Shorts Creator</h1>
        <p className="text-gray-400">
          Turn long videos into viral short-form clips with AI
        </p>
      </header>

      <UploadForm onJobCreated={handleJobCreated} disabled={status === "running"} />

      {jobId && status === "running" && <JobProgress progress={progress} />}

      {status === "error" && (
        <div className="mt-6 p-4 bg-red-900/50 border border-red-700 rounded-lg text-red-200">
          <p className="font-semibold">Error</p>
          <p className="text-sm mt-1">{error}</p>
        </div>
      )}

      {status === "complete" && jobClips.length > 0 && (
        <ClipList clips={jobClips} jobId={jobId} />
      )}
    </div>
  );
}

import { useState, useEffect } from "react";
import { useParams } from "react-router-dom";
import Navbar from "../components/Navbar";
import ClipCard from "../components/ClipCard";
import { ClipVersionsProvider } from "../contexts/ClipVersionsContext";
import { getJob } from "../api";
import { statusLabel } from "../jobStatus";

export default function ABTestPage() {
  const { jobIds } = useParams();
  const [jobs, setJobs] = useState([]);

  useEffect(() => {
    if (!jobIds) return;
    const ids = jobIds.split(",");
    Promise.all(ids.map((id) => getJob(id))).then(setJobs);
  }, [jobIds]);

  return (
    <div className="min-h-screen bg-gray-50">
      <Navbar />
      <div className="max-w-6xl mx-auto px-4 py-8">
        <h1 className="text-2xl font-bold text-gray-900 mb-6">A/B Prompt Test</h1>

        {jobs.length === 0 ? (
          <p className="text-gray-400">Loading comparison...</p>
        ) : (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            {jobs.map((job, i) => (
              <div key={job.id} className="space-y-3">
                <div className="bg-white border border-gray-200 rounded-lg p-3">
                  <h2 className="text-sm font-semibold text-gray-700">
                    Variant {String.fromCharCode(65 + i)}
                  </h2>
                  {job.prompt_version && (
                    <p className="text-xs text-gray-400 mt-1">
                      Prompt v{job.prompt_version.version} ({job.prompt_version.min_clip_duration}-
                      {job.prompt_version.max_clip_duration}s)
                    </p>
                  )}
                  <p className="text-xs text-gray-400">
                    Status: {statusLabel(job.status)} | Clips: {job.clips?.length || 0}
                  </p>
                </div>
                <ClipVersionsProvider clipIds={(job.clips || []).map((c) => c.id)}>
                  {job.clips?.map((clip) => (
                    <ClipCard key={clip.index} clip={clip} jobId={job.id} />
                  ))}
                </ClipVersionsProvider>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

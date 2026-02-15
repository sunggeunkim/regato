import { useState, useEffect } from "react";
import Navbar from "../components/Navbar";
import { getAnalyticsOverview, getAnalyticsPipelineTimes, getAnalyticsStorage } from "../api";

export default function AnalyticsPage() {
  const [overview, setOverview] = useState(null);
  const [pipelineTimes, setPipelineTimes] = useState([]);
  const [storage, setStorage] = useState([]);

  useEffect(() => {
    getAnalyticsOverview().then(setOverview);
    getAnalyticsPipelineTimes().then(data => setPipelineTimes(data.stages || []));
    getAnalyticsStorage().then(data => setStorage(data.projects || []));
  }, []);

  const formatBytes = (bytes) => {
    if (bytes === 0) return "0 B";
    const k = 1024;
    const sizes = ["B", "KB", "MB", "GB"];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + " " + sizes[i];
  };

  return (
    <div className="min-h-screen bg-gray-50">
      <Navbar />
      <div className="max-w-4xl mx-auto px-4 py-8">
        <h1 className="text-2xl font-bold text-gray-900 mb-6">Analytics</h1>

        {/* Overview Cards */}
        {overview && (
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-8">
            <div className="bg-white border border-gray-200 rounded-lg p-4">
              <p className="text-sm text-gray-500">Total Jobs</p>
              <p className="text-2xl font-bold text-gray-900">{overview.total_jobs}</p>
            </div>
            <div className="bg-white border border-gray-200 rounded-lg p-4">
              <p className="text-sm text-gray-500">Total Clips</p>
              <p className="text-2xl font-bold text-gray-900">{overview.total_clips}</p>
            </div>
            <div className="bg-white border border-gray-200 rounded-lg p-4">
              <p className="text-sm text-gray-500">Storage Used</p>
              <p className="text-2xl font-bold text-gray-900">{formatBytes(overview.total_storage_bytes)}</p>
            </div>
            <div className="bg-white border border-gray-200 rounded-lg p-4">
              <p className="text-sm text-gray-500">Completed</p>
              <p className="text-2xl font-bold text-gray-900">{overview.completed_jobs}</p>
            </div>
          </div>
        )}

        {/* Pipeline Times */}
        {pipelineTimes.length > 0 && (
          <div className="bg-white border border-gray-200 rounded-lg p-4 mb-6">
            <h2 className="text-sm font-semibold text-gray-700 mb-3">Average Pipeline Stage Times</h2>
            <div className="space-y-2">
              {pipelineTimes.map((s) => (
                <div key={s.stage} className="flex items-center gap-3">
                  <span className="text-sm text-gray-600 w-28">{s.stage}</span>
                  <div className="flex-1 bg-gray-100 rounded-full h-4 overflow-hidden">
                    <div
                      className="bg-blue-500 h-full rounded-full"
                      style={{ width: `${Math.min((s.avg_seconds / 60) * 100, 100)}%` }}
                    />
                  </div>
                  <span className="text-xs text-gray-400 w-16 text-right">{s.avg_seconds.toFixed(1)}s</span>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Storage Breakdown */}
        {storage.length > 0 && (
          <div className="bg-white border border-gray-200 rounded-lg p-4">
            <h2 className="text-sm font-semibold text-gray-700 mb-3">Storage by Project</h2>
            <div className="space-y-1">
              {storage.map((p) => (
                <div key={p.project_id} className="flex items-center justify-between text-sm py-1">
                  <span className="text-gray-700">{p.project_name}</span>
                  <span className="text-gray-400">{formatBytes(p.storage_bytes)}</span>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

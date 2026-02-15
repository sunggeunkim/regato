import { useState } from "react";
import { createBatchJobs } from "../api";

export default function BatchUpload({ projectId, onJobsCreated }) {
  const [urls, setUrls] = useState("");
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();
    const urlList = urls.split("\n").map(u => u.trim()).filter(Boolean);
    if (!urlList.length) return;
    setLoading(true);
    try {
      const data = await createBatchJobs(projectId, urlList);
      onJobsCreated?.(data.job_ids || []);
      setUrls("");
    } catch (err) {
      console.error(err);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="border border-gray-200 rounded-lg p-4">
      <h3 className="text-sm font-semibold text-gray-700 mb-2">Batch Upload</h3>
      <form onSubmit={handleSubmit} className="space-y-2">
        <textarea value={urls} onChange={e => setUrls(e.target.value)} placeholder="Paste YouTube URLs, one per line..." rows={4} className="w-full text-sm bg-white border border-gray-300 rounded-lg px-3 py-2 text-gray-900 placeholder-gray-400 focus:outline-none focus:border-blue-500 resize-y" />
        <button type="submit" disabled={loading || !urls.trim()} className="text-sm bg-blue-600 text-white px-4 py-1.5 rounded hover:bg-blue-700 disabled:opacity-50">
          {loading ? "Creating..." : "Create Jobs"}
        </button>
      </form>
    </div>
  );
}

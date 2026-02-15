import { useState } from "react";
import { shareJob, unshareJob } from "../api";

export default function ShareButton({ job, onUpdate }) {
  const [loading, setLoading] = useState(false);
  const shared = job.shared_with_tenant;

  async function toggle() {
    setLoading(true);
    try {
      if (shared) {
        await unshareJob(job.id);
      } else {
        await shareJob(job.id);
      }
      onUpdate?.();
    } catch (err) {
      console.error("Failed to toggle sharing:", err);
    }
    setLoading(false);
  }

  return (
    <button
      onClick={toggle}
      disabled={loading}
      className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium transition-colors ${
        shared
          ? "bg-green-50 text-green-700 border border-green-200 hover:bg-green-100"
          : "bg-gray-50 text-gray-600 border border-gray-200 hover:bg-gray-100"
      } disabled:opacity-50`}
    >
      <svg
        xmlns="http://www.w3.org/2000/svg"
        viewBox="0 0 20 20"
        fill="currentColor"
        className="w-3.5 h-3.5"
      >
        <path d="M13 4.5a2.5 2.5 0 1 1 .702 1.737L6.97 9.604a2.518 2.518 0 0 1 0 .799l6.733 3.366a2.5 2.5 0 1 1-.671 1.341l-6.733-3.366a2.5 2.5 0 1 1 0-3.482l6.733-3.366A2.52 2.52 0 0 1 13 4.5z" />
      </svg>
      {loading ? "..." : shared ? "Shared with Team" : "Share with Team"}
    </button>
  );
}

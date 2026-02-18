import { useState, useEffect } from "react";
import { useAuth } from "../contexts/AuthContext";
import Navbar from "../components/Navbar";
import { getUserStats } from "../api";

export default function ProfilePage() {
  const { user } = useAuth();
  const [stats, setStats] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    loadStats();
  }, []);

  const loadStats = async () => {
    try {
      const data = await getUserStats();
      setStats(data);
    } catch (err) {
      console.error("Failed to load stats:", err);
    } finally {
      setLoading(false);
    }
  };

  const formatDate = (isoString) => {
    return new Date(isoString).toLocaleDateString("en-US", {
      year: "numeric",
      month: "long",
      day: "numeric",
    });
  };

  return (
    <div className="min-h-screen bg-gray-50">
      <Navbar />
      <div className="max-w-4xl mx-auto px-4 py-8">
        <h1 className="text-3xl font-bold text-gray-900 mb-8">Profile</h1>

        {/* User Info Card */}
        <div className="bg-white border border-gray-200 rounded-lg p-6 mb-6">
          <div className="flex items-start gap-6">
            {user?.picture_url && (
              <img
                src={user.picture_url}
                alt={user.name}
                className="w-24 h-24 rounded-full border-2 border-gray-200"
                referrerPolicy="no-referrer"
              />
            )}
            <div className="flex-1">
              <h2 className="text-2xl font-semibold text-gray-900 mb-2">
                {user?.name}
              </h2>
              <p className="text-gray-600 mb-1">{user?.email}</p>
              <div className="flex items-center gap-3 mt-3">
                <span className="inline-flex items-center px-3 py-1 rounded-full text-sm font-medium bg-blue-50 text-blue-700 capitalize">
                  {user?.role}
                </span>
                {stats && (
                  <span className="text-sm text-gray-500">
                    Member since {formatDate(stats.member_since)}
                  </span>
                )}
              </div>
            </div>
          </div>
        </div>

        {/* Stats Grid */}
        {loading ? (
          <div className="text-center py-12">
            <p className="text-gray-500">Loading statistics...</p>
          </div>
        ) : stats ? (
          <div>
            <h3 className="text-xl font-semibold text-gray-900 mb-4">
              Statistics
            </h3>
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {/* Total Jobs */}
              <div className="bg-white border border-gray-200 rounded-lg p-6">
                <div className="text-sm text-gray-500 mb-1">Total Jobs</div>
                <div className="text-3xl font-bold text-gray-900">
                  {stats.total_jobs}
                </div>
              </div>

              {/* Jobs This Month */}
              <div className="bg-white border border-gray-200 rounded-lg p-6">
                <div className="text-sm text-gray-500 mb-1">Jobs This Month</div>
                <div className="text-3xl font-bold text-blue-600">
                  {stats.jobs_this_month}
                </div>
              </div>

              {/* Completed Jobs */}
              <div className="bg-white border border-gray-200 rounded-lg p-6">
                <div className="text-sm text-gray-500 mb-1">Completed Jobs</div>
                <div className="text-3xl font-bold text-green-600">
                  {stats.completed_jobs}
                </div>
              </div>

              {/* Total Clips */}
              <div className="bg-white border border-gray-200 rounded-lg p-6">
                <div className="text-sm text-gray-500 mb-1">Total Clips</div>
                <div className="text-3xl font-bold text-gray-900">
                  {stats.total_clips}
                </div>
              </div>

              {/* Clips This Month */}
              <div className="bg-white border border-gray-200 rounded-lg p-6">
                <div className="text-sm text-gray-500 mb-1">Clips This Month</div>
                <div className="text-3xl font-bold text-purple-600">
                  {stats.clips_this_month}
                </div>
              </div>

              {/* Success Rate (placeholder for future) */}
              <div className="bg-white border border-gray-200 rounded-lg p-6">
                <div className="text-sm text-gray-500 mb-1">Success Rate</div>
                <div className="text-3xl font-bold text-gray-900">
                  {stats.total_jobs > 0
                    ? Math.round((stats.completed_jobs / stats.total_jobs) * 100)
                    : 0}
                  <span className="text-lg text-gray-500">%</span>
                </div>
              </div>
            </div>
          </div>
        ) : (
          <div className="text-center py-12">
            <p className="text-gray-500">Failed to load statistics</p>
          </div>
        )}
      </div>
    </div>
  );
}

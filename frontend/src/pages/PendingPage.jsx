import { useAuth } from "../contexts/AuthContext";

export default function PendingPage() {
  const { user, logout, refreshUser } = useAuth();

  return (
    <div className="flex flex-col items-center justify-center min-h-screen px-4">
      <div className="bg-white border border-gray-200 rounded-lg p-8 max-w-md text-center">
        <div className="w-12 h-12 bg-yellow-600/20 rounded-full flex items-center justify-center mx-auto mb-4">
          <svg
            className="w-6 h-6 text-yellow-500"
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth={2}
              d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z"
            />
          </svg>
        </div>
        <h2 className="text-xl font-bold text-gray-900 mb-2">Pending Approval</h2>
        <p className="text-gray-500 text-sm mb-4">
          Your account ({user?.email}) is waiting for admin approval. You'll be
          able to use the app once an administrator approves your access.
        </p>
        <div className="flex gap-3 justify-center">
          <button
            onClick={refreshUser}
            className="bg-blue-600 hover:bg-blue-700 text-white text-sm px-4 py-2 rounded-lg transition-colors"
          >
            Check again
          </button>
          <button
            onClick={logout}
            className="bg-gray-100 hover:bg-gray-200 text-gray-600 text-sm px-4 py-2 rounded-lg transition-colors"
          >
            Sign out
          </button>
        </div>
      </div>
    </div>
  );
}

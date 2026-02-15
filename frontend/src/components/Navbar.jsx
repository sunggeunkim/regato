import { Link } from "react-router-dom";
import { useAuth } from "../contexts/AuthContext";

export default function Navbar() {
  const { user, logout } = useAuth();

  return (
    <nav className="bg-white border-b border-gray-200">
      <div className="max-w-7xl mx-auto px-4 h-14 flex items-center justify-between">
        <div className="flex items-center gap-6">
          <Link to="/" className="text-lg font-bold text-gray-900">
            Shorts Creator
          </Link>
          <Link to="/" className="text-sm text-gray-500 hover:text-gray-900">
            Dashboard
          </Link>
          <Link to="/clips" className="text-sm text-gray-500 hover:text-gray-900">
            Clip Library
          </Link>
          <Link to="/analytics" className="text-sm text-gray-500 hover:text-gray-900">
            Analytics
          </Link>
          <Link to="/montage" className="text-sm text-gray-500 hover:text-gray-900">
            Montage
          </Link>
          {user?.role === "admin" && (
            <Link to="/admin" className="text-sm text-gray-500 hover:text-gray-900">
              Admin
            </Link>
          )}
        </div>
        <div className="flex items-center gap-3">
          {user?.picture_url && (
            <img
              src={user.picture_url}
              alt=""
              className="w-7 h-7 rounded-full"
              referrerPolicy="no-referrer"
            />
          )}
          <span className="text-sm text-gray-600">{user?.name}</span>
          <button
            onClick={logout}
            className="text-sm text-gray-400 hover:text-gray-700 ml-2"
          >
            Sign out
          </button>
        </div>
      </div>
    </nav>
  );
}

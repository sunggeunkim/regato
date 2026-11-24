import { Navigate, useLocation } from "react-router-dom";
import { useAuth } from "../contexts/AuthContext";
import LoadingSpinner from "./LoadingSpinner";
import { rememberReturnPath } from "../returnPath";

export default function ProtectedRoute({ children, requireAdmin = false }) {
  const { user, loading } = useAuth();
  const location = useLocation();

  if (loading) return <LoadingSpinner />;
  if (!user) {
    // Remembered so that signing in comes back here - a clip link opened while
    // signed out would otherwise end on the dashboard. App picks it up.
    rememberReturnPath(window.sessionStorage, location.pathname + location.search + location.hash);
    return <Navigate to="/login" />;
  }
  if (user.role === "pending") return <Navigate to="/pending" />;
  if (requireAdmin && user.role !== "admin") return <Navigate to="/" />;

  return children;
}

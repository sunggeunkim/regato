import { useEffect } from "react";
import { Routes, Route, Navigate, useNavigate } from "react-router-dom";
import { useAuth } from "./contexts/AuthContext";
import { takeReturnPath } from "./returnPath";
import ProtectedRoute from "./components/ProtectedRoute";
import LoadingSpinner from "./components/LoadingSpinner";
import LoginPage from "./pages/LoginPage";
import PendingPage from "./pages/PendingPage";
import DashboardPage from "./pages/DashboardPage";
import JobDetailPage from "./pages/JobDetailPage";
import ProjectPage from "./pages/ProjectPage";
import ClipLibraryPage from "./pages/ClipLibraryPage";
import ABTestPage from "./pages/ABTestPage";
import AdminPage from "./pages/AdminPage";
import TenantPage from "./pages/TenantPage";
import ProfilePage from "./pages/ProfilePage";

export default function App() {
  const { user, loading } = useAuth();
  const navigate = useNavigate();

  // Google sign-in always comes back to `/`. If a protected page sent this
  // person to sign in, go back to it now - once, and never for a pending user,
  // who belongs on the pending page.
  useEffect(() => {
    if (!user || user.role === "pending") return;
    const returnPath = takeReturnPath(window.sessionStorage);
    if (returnPath) navigate(returnPath, { replace: true });
  }, [user, navigate]);

  if (loading) return <LoadingSpinner />;

  return (
    <Routes>
      <Route
        path="/login"
        element={user ? <Navigate to="/" /> : <LoginPage />}
      />
      <Route
        path="/pending"
        element={
          user?.role === "pending" ? <PendingPage /> : <Navigate to="/" />
        }
      />
      <Route
        path="/"
        element={
          <ProtectedRoute>
            <DashboardPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/jobs/:jobId"
        element={
          <ProtectedRoute>
            <JobDetailPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/jobs/:jobId/clips/:clipId"
        element={
          <ProtectedRoute>
            <JobDetailPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/projects/:projectId"
        element={
          <ProtectedRoute>
            <ProjectPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/clips"
        element={
          <ProtectedRoute>
            <ClipLibraryPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/ab-test/:jobIds"
        element={
          <ProtectedRoute>
            <ABTestPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/tenants/new"
        element={
          <ProtectedRoute>
            <TenantPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/tenants/:tenantId"
        element={
          <ProtectedRoute>
            <TenantPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/admin"
        element={
          <ProtectedRoute requireAdmin>
            <AdminPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/profile"
        element={
          <ProtectedRoute>
            <ProfilePage />
          </ProtectedRoute>
        }
      />
    </Routes>
  );
}

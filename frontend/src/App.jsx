import { Routes, Route, Navigate, matchPath } from "react-router-dom";
import { useAuth } from "./contexts/AuthContext";
import ProtectedRoute from "./components/ProtectedRoute";
import ChunkedPage from "./components/ChunkedPage";
import LoadingSpinner from "./components/LoadingSpinner";
import { pageChunk } from "./pageChunk";

// One page is one chunk, and this table is the only place that says so: the
// routes below are built from it, and so is the preload that starts the right
// chunk downloading before anything renders. The app used to ship every page
// - the admin screens, the workspace screens, the A/B test comparison, the
// clip editor behind a job page - in the one file a browser has to download
// and parse before it can draw anything.
//
// `access` is who the route is for: "anyone" is a signed-out visitor,
// "pending" is an account waiting for approval, and "approved"/"admin" go
// through ProtectedRoute.
//
// Two URLs share the tenant page, so they share its chunk.
const tenantPage = pageChunk(() => import("./pages/TenantPage"));

export const ROUTES = [
  { path: "/login", access: "anyone", chunk: pageChunk(() => import("./pages/LoginPage")) },
  { path: "/pending", access: "pending", chunk: pageChunk(() => import("./pages/PendingPage")) },
  { path: "/", access: "approved", chunk: pageChunk(() => import("./pages/DashboardPage")) },
  { path: "/jobs/:jobId", access: "approved", chunk: pageChunk(() => import("./pages/JobDetailPage")) },
  { path: "/projects/:projectId", access: "approved", chunk: pageChunk(() => import("./pages/ProjectPage")) },
  { path: "/clips", access: "approved", chunk: pageChunk(() => import("./pages/ClipLibraryPage")) },
  { path: "/ab-test/:jobIds", access: "approved", chunk: pageChunk(() => import("./pages/ABTestPage")) },
  { path: "/tenants/new", access: "approved", chunk: tenantPage },
  { path: "/tenants/:tenantId", access: "approved", chunk: tenantPage },
  { path: "/admin", access: "admin", chunk: pageChunk(() => import("./pages/AdminPage")) },
  { path: "/profile", access: "approved", chunk: pageChunk(() => import("./pages/ProfilePage")) },
];

/** Start the chunk this URL names, and answer which route that was.
 *
 *  Called before the first render, so the page downloads alongside the auth
 *  check rather than after it answers.
 */
export function preloadPageFor(pathname) {
  const route = ROUTES.find((r) => matchPath(r.path, pathname));
  if (route) route.chunk.load();
  return route;
}

function guarded(route, user) {
  const page = <ChunkedPage chunk={route.chunk} />;
  if (route.access === "anyone") return user ? <Navigate to="/" /> : page;
  if (route.access === "pending") {
    return user?.role === "pending" ? page : <Navigate to="/" />;
  }
  return (
    <ProtectedRoute requireAdmin={route.access === "admin"}>{page}</ProtectedRoute>
  );
}

export default function App() {
  const { user, loading } = useAuth();

  if (loading) return <LoadingSpinner />;

  return (
    <Routes>
      {ROUTES.map((route) => (
        <Route key={route.path} path={route.path} element={guarded(route, user)} />
      ))}
    </Routes>
  );
}

import { useEffect, useRef, useState } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { useAuth } from "../contexts/AuthContext";
import { listProjects } from "../api";

function TenantSwitcher() {
  const { user, switchTenant, clearTenant } = useAuth();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const ref = useRef(null);

  useEffect(() => {
    const handleClick = (e) => {
      if (ref.current && !ref.current.contains(e.target)) setOpen(false);
    };
    document.addEventListener("mousedown", handleClick);
    return () => document.removeEventListener("mousedown", handleClick);
  }, []);

  const hasTeams = user?.tenants?.length > 0;
  const label = user?.active_tenant?.name || "Personal";

  if (!hasTeams) {
    return (
      <Link
        to="/tenants/new"
        className="text-sm text-gray-500 hover:text-blue-600"
        title="Create a team workspace to collaborate with others"
      >
        Create Team
      </Link>
    );
  }

  return (
    <div className="relative" ref={ref}>
      <button
        onClick={() => setOpen(!open)}
        className="text-sm px-3 py-1 rounded-md border border-gray-300 bg-white hover:bg-gray-50 text-gray-700"
        title="Switch between personal workspace and team workspaces"
      >
        {label} <span className="text-gray-400 ml-1">&#9662;</span>
      </button>
      {open && (
        <div className="absolute right-0 top-full mt-1 w-56 bg-white border border-gray-200 rounded-md shadow-lg z-50">
          <button
            onClick={async () => { await clearTenant(); setOpen(false); navigate("/"); }}
            className={`block w-full text-left px-4 py-2 text-sm hover:bg-gray-50 ${!user.active_tenant_id ? "font-semibold text-blue-600" : "text-gray-700"}`}
          >
            Personal
          </button>
          <div className="border-t border-gray-100" />
          {user.tenants.map((t) => (
            <button
              key={t.id}
              onClick={async () => { await switchTenant(t.id); setOpen(false); navigate("/"); }}
              className={`block w-full text-left px-4 py-2 text-sm hover:bg-gray-50 ${user.active_tenant_id === t.id ? "font-semibold text-blue-600" : "text-gray-700"}`}
            >
              {t.name}
              <span className="text-xs text-gray-400 ml-2">{t.role}</span>
            </button>
          ))}
          <div className="border-t border-gray-100" />
          {user.active_tenant_id && (
            <Link
              to={`/tenants/${user.active_tenant_id}`}
              onClick={() => setOpen(false)}
              className="block px-4 py-2 text-sm text-gray-500 hover:bg-gray-50"
            >
              Manage Team
            </Link>
          )}
          <Link
            to="/tenants/new"
            onClick={() => setOpen(false)}
            className="block px-4 py-2 text-sm text-blue-600 hover:bg-gray-50"
          >
            + Create Team
          </Link>
        </div>
      )}
    </div>
  );
}

// Project switcher: current project is derived from the URL (/projects/:id).
// Selecting a project navigates there; "All projects" returns to the dashboard.
function ProjectSwitcher() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const match = useMatch("/projects/:projectId");
  const activeId = match?.params?.projectId || null;
  const [projects, setProjects] = useState([]);
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  const activeTenantId = user?.active_tenant_id || null;

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const data = await listProjects({ tenantId: activeTenantId });
        if (!cancelled) setProjects(data.projects || []);
      } catch {
        if (!cancelled) setProjects([]);
      }
    })();
    return () => { cancelled = true; };
  }, [activeTenantId, open]);

  useEffect(() => {
    const handleClick = (e) => {
      if (ref.current && !ref.current.contains(e.target)) setOpen(false);
    };
    document.addEventListener("mousedown", handleClick);
    return () => document.removeEventListener("mousedown", handleClick);
  }, []);

  const activeProject = projects.find((p) => p.id === activeId) || null;
  const label = activeProject ? activeProject.name : "All projects";

  return (
    <div className="relative" ref={ref}>
      <button
        onClick={() => setOpen(!open)}
        className="text-sm px-3 py-1 rounded-md border border-gray-300 bg-white hover:bg-gray-50 text-gray-700 max-w-[200px] truncate"
        title="Switch project"
      >
        <span className="text-gray-400 mr-1">Project:</span>
        <span className={activeProject ? "font-medium" : ""}>{label}</span>
        <span className="text-gray-400 ml-1">&#9662;</span>
      </button>
      {open && (
        <div className="absolute right-0 top-full mt-1 w-64 max-h-[60vh] overflow-y-auto bg-white border border-gray-200 rounded-md shadow-lg z-50">
          <button
            onClick={() => { setOpen(false); navigate("/"); }}
            className={`block w-full text-left px-4 py-2 text-sm hover:bg-gray-50 ${!activeId ? "font-semibold text-blue-600" : "text-gray-700"}`}
          >
            All projects
          </button>
          {projects.length > 0 && <div className="border-t border-gray-100" />}
          {projects.map((p) => (
            <button
              key={p.id}
              onClick={() => { setOpen(false); navigate(`/projects/${p.id}`); }}
              className={`block w-full text-left px-4 py-2 text-sm hover:bg-gray-50 truncate ${activeId === p.id ? "font-semibold text-blue-600" : "text-gray-700"}`}
              title={p.name}
            >
              {p.name}
              <span className="text-xs text-gray-400 ml-2">{p.job_count || 0}</span>
            </button>
          ))}
          <div className="border-t border-gray-100" />
          <Link
            to="/?new=project"
            onClick={() => setOpen(false)}
            className="block px-4 py-2 text-sm text-blue-600 hover:bg-gray-50"
          >
            + New project
          </Link>
        </div>
      )}
    </div>
  );
}

export default function Navbar() {
  const { user, logout } = useAuth();

  return (
    <nav className="bg-white border-b border-gray-200">
      <div className="max-w-7xl mx-auto px-4 h-14 flex items-center justify-between">
        <div className="flex items-center gap-6">
          <Link to="/" className="text-lg font-bold text-gray-900">
            RegaMoment
          </Link>
          <Link to="/" className="text-sm text-gray-500 hover:text-gray-900" title="View all your video processing jobs">
            Dashboard
          </Link>
          <Link to="/clips" className="text-sm text-gray-500 hover:text-gray-900" title="Browse all clips across all jobs">
            Clip Library
          </Link>
          {user?.role === "admin" && (
            <Link to="/admin" className="text-sm text-gray-500 hover:text-gray-900">
              Admin
            </Link>
          )}
        </div>
        <div className="flex items-center gap-3">
          <ProjectSwitcher />
          <TenantSwitcher />
          <Link
            to="/profile"
            className="flex items-center gap-2 hover:opacity-75 transition-opacity"
            title="View your profile and statistics"
          >
            {user?.picture_url && (
              <img
                src={user.picture_url}
                alt=""
                className="w-7 h-7 rounded-full"
                referrerPolicy="no-referrer"
              />
            )}
            <span className="text-sm text-gray-600">{user?.name}</span>
          </Link>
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

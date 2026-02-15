import { useState, useEffect } from "react";
import { useParams, useNavigate } from "react-router-dom";
import Navbar from "../components/Navbar";
import { useAuth } from "../contexts/AuthContext";
import {
  getTenant,
  updateTenant,
  deleteTenant,
  inviteTenantMember,
  updateTenantMemberRole,
  removeTenantMember,
  createTenant,
} from "../api";

const ROLE_DESCRIPTIONS = {
  owner: "Full control. Can manage members, rename, and delete the team.",
  admin: "Can invite and remove members, change roles, and rename the team.",
  member: "Can create and edit projects and jobs within the team.",
  viewer: "Read-only access to team projects and jobs.",
};

export default function TenantPage() {
  const { tenantId } = useParams();
  const navigate = useNavigate();
  const { user, refreshUser } = useAuth();
  const [tenant, setTenant] = useState(null);
  const [loading, setLoading] = useState(true);
  const [editName, setEditName] = useState("");
  const [editing, setEditing] = useState(false);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState("member");
  const [creating, setCreating] = useState(!tenantId);
  const [newName, setNewName] = useState("");

  const myRole = user?.tenants?.find((t) => t.id === tenantId)?.role;
  const canManage = myRole === "owner" || myRole === "admin" || user?.role === "admin";

  useEffect(() => {
    if (!tenantId) {
      setLoading(false);
      setCreating(true);
      return;
    }
    setCreating(false);
    loadTenant();
  }, [tenantId]);

  async function loadTenant() {
    setLoading(true);
    try {
      const data = await getTenant(tenantId);
      setTenant(data);
      setEditName(data.name);
    } catch {
      setTenant(null);
    }
    setLoading(false);
  }

  async function handleCreate() {
    if (!newName.trim()) return;
    const result = await createTenant(newName.trim());
    await refreshUser();
    navigate(`/tenants/${result.id}`);
  }

  async function handleRename() {
    if (!editName.trim()) return;
    await updateTenant(tenantId, editName.trim());
    setEditing(false);
    await loadTenant();
    await refreshUser();
  }

  async function handleDelete() {
    if (!confirm("Delete this team? This cannot be undone.")) return;
    await deleteTenant(tenantId);
    await refreshUser();
    navigate("/");
  }

  async function handleInvite(e) {
    e.preventDefault();
    if (!inviteEmail.trim()) return;
    await inviteTenantMember(tenantId, inviteEmail.trim(), inviteRole);
    setInviteEmail("");
    await loadTenant();
  }

  async function handleRoleChange(userId, role) {
    await updateTenantMemberRole(tenantId, userId, role);
    await loadTenant();
  }

  async function handleRemove(userId) {
    if (!confirm("Remove this member?")) return;
    await removeTenantMember(tenantId, userId);
    await loadTenant();
    await refreshUser();
  }

  if (creating) {
    return (
      <>
        <Navbar />
        <div className="max-w-xl mx-auto px-4 py-8">
          <h1 className="text-xl font-bold mb-2">Create Team</h1>
          <p className="text-sm text-gray-500 mb-4">
            Teams let you share projects and jobs with other people. You can invite members and control what they can do with roles.
          </p>
          <div className="flex gap-2 mb-6">
            <input
              type="text"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="Team name"
              className="flex-1 border border-gray-300 rounded-md px-3 py-2 text-sm"
              onKeyDown={(e) => e.key === "Enter" && handleCreate()}
            />
            <button
              onClick={handleCreate}
              disabled={!newName.trim()}
              className="bg-blue-600 text-white px-4 py-2 rounded-md text-sm hover:bg-blue-700 disabled:opacity-50"
            >
              Create
            </button>
          </div>
          <div className="border border-gray-200 rounded-md p-4">
            <h2 className="text-sm font-semibold text-gray-600 mb-3">Team Roles</h2>
            <div className="space-y-2">
              {Object.entries(ROLE_DESCRIPTIONS).map(([role, desc]) => (
                <div key={role} className="flex gap-2">
                  <span className="text-sm font-medium text-gray-700 capitalize w-16">{role}</span>
                  <span className="text-sm text-gray-500">{desc}</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      </>
    );
  }

  if (loading) {
    return (
      <>
        <Navbar />
        <div className="max-w-3xl mx-auto px-4 py-8 text-gray-500">Loading...</div>
      </>
    );
  }

  if (!tenant) {
    return (
      <>
        <Navbar />
        <div className="max-w-3xl mx-auto px-4 py-8 text-gray-500">Team not found.</div>
      </>
    );
  }

  return (
    <>
      <Navbar />
      <div className="max-w-3xl mx-auto px-4 py-8">
        <div className="flex items-center justify-between mb-6">
          {editing ? (
            <div className="flex items-center gap-2">
              <input
                type="text"
                value={editName}
                onChange={(e) => setEditName(e.target.value)}
                className="border border-gray-300 rounded-md px-3 py-1 text-lg font-bold"
              />
              <button onClick={handleRename} className="text-sm text-blue-600 hover:underline">Save</button>
              <button onClick={() => setEditing(false)} className="text-sm text-gray-400 hover:underline">Cancel</button>
            </div>
          ) : (
            <h1 className="text-xl font-bold">{tenant.name}</h1>
          )}
          {canManage && !editing && (
            <div className="flex items-center gap-3">
              <button onClick={() => setEditing(true)} className="text-sm text-gray-500 hover:text-gray-700">Rename</button>
              {myRole === "owner" && (
                <button onClick={handleDelete} className="text-sm text-red-500 hover:text-red-700">Delete</button>
              )}
            </div>
          )}
        </div>

        <h2 className="text-sm font-semibold text-gray-500 uppercase tracking-wide mb-3">Members</h2>
        <div className="border border-gray-200 rounded-md divide-y divide-gray-100 mb-6">
          {tenant.members?.map((m) => (
            <div key={m.user_id} className="flex items-center justify-between px-4 py-3">
              <div className="flex items-center gap-3">
                {m.picture_url && (
                  <img src={m.picture_url} alt="" className="w-7 h-7 rounded-full" referrerPolicy="no-referrer" />
                )}
                <div>
                  <p className="text-sm font-medium text-gray-900">{m.name}</p>
                  <p className="text-xs text-gray-400">{m.email}</p>
                </div>
              </div>
              <div className="flex items-center gap-2">
                {canManage && m.role !== "owner" ? (
                  <select
                    value={m.role}
                    onChange={(e) => handleRoleChange(m.user_id, e.target.value)}
                    className="text-xs border border-gray-200 rounded px-2 py-1"
                    title={ROLE_DESCRIPTIONS[m.role]}
                  >
                    <option value="admin" title={ROLE_DESCRIPTIONS.admin}>Admin</option>
                    <option value="member" title={ROLE_DESCRIPTIONS.member}>Member</option>
                    <option value="viewer" title={ROLE_DESCRIPTIONS.viewer}>Viewer</option>
                  </select>
                ) : (
                  <span className="text-xs text-gray-500 capitalize" title={ROLE_DESCRIPTIONS[m.role]}>{m.role}</span>
                )}
                {canManage && m.role !== "owner" && m.user_id !== user?.id && (
                  <button onClick={() => handleRemove(m.user_id)} className="text-xs text-red-500 hover:underline">Remove</button>
                )}
                {m.user_id === user?.id && m.role !== "owner" && (
                  <button onClick={() => handleRemove(m.user_id)} className="text-xs text-gray-400 hover:underline">Leave</button>
                )}
              </div>
            </div>
          ))}
        </div>

        {canManage && (
          <>
            <h2 className="text-sm font-semibold text-gray-500 uppercase tracking-wide mb-3">Invite Member</h2>
            <form onSubmit={handleInvite} className="flex items-center gap-2 mb-4">
              <input
                type="email"
                value={inviteEmail}
                onChange={(e) => setInviteEmail(e.target.value)}
                placeholder="Email address"
                className="flex-1 border border-gray-300 rounded-md px-3 py-2 text-sm"
              />
              <select
                value={inviteRole}
                onChange={(e) => setInviteRole(e.target.value)}
                className="border border-gray-300 rounded-md px-2 py-2 text-sm"
              >
                <option value="admin">Admin</option>
                <option value="member">Member</option>
                <option value="viewer">Viewer</option>
              </select>
              <button
                type="submit"
                className="bg-blue-600 text-white px-4 py-2 rounded-md text-sm hover:bg-blue-700"
              >
                Invite
              </button>
            </form>
            <p className="text-xs text-gray-400">
              <span className="font-medium">Admin</span> — {ROLE_DESCRIPTIONS.admin}{" "}
              <span className="font-medium">Member</span> — {ROLE_DESCRIPTIONS.member}{" "}
              <span className="font-medium">Viewer</span> — {ROLE_DESCRIPTIONS.viewer}
            </p>
          </>
        )}
      </div>
    </>
  );
}

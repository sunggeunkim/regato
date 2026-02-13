import { useState, useEffect, useCallback } from "react";
import Navbar from "../components/Navbar";
import { listUsers, updateUserRole, deleteUser, getAdminStats } from "../api";

export default function AdminPage() {
  const [users, setUsers] = useState([]);
  const [stats, setStats] = useState(null);
  const [roleFilter, setRoleFilter] = useState("");

  const fetchUsers = useCallback(async () => {
    const data = await listUsers(roleFilter || null);
    setUsers(data.users);
  }, [roleFilter]);

  const fetchStats = useCallback(async () => {
    const data = await getAdminStats();
    setStats(data);
  }, []);

  useEffect(() => {
    fetchUsers();
    fetchStats();
  }, [fetchUsers, fetchStats]);

  const handleRoleChange = async (userId, newRole) => {
    await updateUserRole(userId, newRole);
    fetchUsers();
    fetchStats();
  };

  const handleDelete = async (userId, name) => {
    if (!confirm(`Delete user "${name}"? This cannot be undone.`)) return;
    await deleteUser(userId);
    fetchUsers();
    fetchStats();
  };

  return (
    <div className="min-h-screen bg-gray-50">
      <Navbar />
      <div className="max-w-5xl mx-auto px-4 py-8">
        <h1 className="text-2xl font-bold text-gray-900 mb-6">Admin Panel</h1>

        {/* Stats */}
        {stats && (
          <div className="grid grid-cols-3 gap-4 mb-8">
            <div className="bg-white border border-gray-200 rounded-lg p-4">
              <p className="text-2xl font-bold text-gray-900">{stats.total_users}</p>
              <p className="text-sm text-gray-500">Total Users</p>
            </div>
            <div className="bg-white border border-gray-200 rounded-lg p-4">
              <p className="text-2xl font-bold text-yellow-400">{stats.pending_users}</p>
              <p className="text-sm text-gray-500">Pending Approval</p>
            </div>
            <div className="bg-white border border-gray-200 rounded-lg p-4">
              <p className="text-2xl font-bold text-gray-900">{stats.total_jobs}</p>
              <p className="text-sm text-gray-500">Total Jobs</p>
            </div>
          </div>
        )}

        {/* Filter */}
        <div className="mb-4">
          <select
            value={roleFilter}
            onChange={(e) => setRoleFilter(e.target.value)}
            className="bg-white border border-gray-300 rounded-lg text-sm text-gray-600 px-3 py-1.5 focus:outline-none"
          >
            <option value="">All roles</option>
            <option value="pending">Pending</option>
            <option value="approved">Approved</option>
            <option value="admin">Admin</option>
          </select>
        </div>

        {/* User table */}
        <div className="bg-white border border-gray-200 rounded-lg overflow-hidden">
          <table className="w-full">
            <thead>
              <tr className="border-b border-gray-200 text-left">
                <th className="px-4 py-3 text-xs font-medium text-gray-400 uppercase">User</th>
                <th className="px-4 py-3 text-xs font-medium text-gray-400 uppercase">Role</th>
                <th className="px-4 py-3 text-xs font-medium text-gray-400 uppercase">Jobs</th>
                <th className="px-4 py-3 text-xs font-medium text-gray-400 uppercase">Joined</th>
                <th className="px-4 py-3 text-xs font-medium text-gray-400 uppercase">Actions</th>
              </tr>
            </thead>
            <tbody>
              {users.map((u) => (
                <tr key={u.id} className="border-b border-gray-100">
                  <td className="px-4 py-3">
                    <div className="flex items-center gap-3">
                      {u.picture_url && (
                        <img
                          src={u.picture_url}
                          alt=""
                          className="w-7 h-7 rounded-full"
                          referrerPolicy="no-referrer"
                        />
                      )}
                      <div>
                        <p className="text-sm text-gray-900">{u.name}</p>
                        <p className="text-xs text-gray-400">{u.email}</p>
                      </div>
                    </div>
                  </td>
                  <td className="px-4 py-3">
                    <select
                      value={u.role}
                      onChange={(e) => handleRoleChange(u.id, e.target.value)}
                      className={`text-xs px-2 py-1 rounded border-0 focus:outline-none ${
                        u.role === "pending"
                          ? "bg-yellow-600/20 text-yellow-400"
                          : u.role === "admin"
                            ? "bg-purple-600/20 text-purple-400"
                            : "bg-green-600/20 text-green-400"
                      }`}
                    >
                      <option value="pending">pending</option>
                      <option value="approved">approved</option>
                      <option value="admin">admin</option>
                    </select>
                  </td>
                  <td className="px-4 py-3 text-sm text-gray-500">{u.job_count}</td>
                  <td className="px-4 py-3 text-sm text-gray-400">
                    {new Date(u.created_at).toLocaleDateString()}
                  </td>
                  <td className="px-4 py-3">
                    <button
                      onClick={() => handleDelete(u.id, u.name)}
                      className="text-xs text-red-500 hover:text-red-600"
                    >
                      Delete
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {users.length === 0 && (
            <p className="text-center text-gray-400 py-8">No users found</p>
          )}
        </div>
      </div>
    </div>
  );
}

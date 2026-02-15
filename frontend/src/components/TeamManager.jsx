import { useState, useEffect, useCallback } from "react";
import { listMembers, inviteMember, updateMemberRole, removeMember } from "../api";

export default function TeamManager({ projectId }) {
  const [members, setMembers] = useState([]);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("viewer");

  const fetch = useCallback(async () => {
    const data = await listMembers(projectId);
    setMembers(data.members || []);
  }, [projectId]);

  useEffect(() => { fetch(); }, [fetch]);

  const handleInvite = async (e) => {
    e.preventDefault();
    if (!email.trim()) return;
    await inviteMember(projectId, email.trim(), role);
    setEmail("");
    fetch();
  };

  return (
    <div className="border border-gray-200 rounded-lg p-4">
      <h3 className="text-sm font-semibold text-gray-700 mb-3">Team</h3>
      <form onSubmit={handleInvite} className="flex gap-2 mb-3">
        <input value={email} onChange={e => setEmail(e.target.value)} placeholder="Email" className="flex-1 text-sm bg-white border border-gray-300 rounded px-2 py-1 focus:outline-none focus:border-blue-500" />
        <select value={role} onChange={e => setRole(e.target.value)} className="text-sm bg-white border border-gray-300 rounded px-2 py-1 text-gray-700">
          <option value="viewer">Viewer</option>
          <option value="editor">Editor</option>
          <option value="admin">Admin</option>
        </select>
        <button type="submit" className="text-sm bg-blue-600 text-white px-3 py-1 rounded hover:bg-blue-700">Invite</button>
      </form>
      <div className="space-y-1">
        {members.map(m => (
          <div key={m.id} className="flex items-center justify-between text-sm py-1">
            <span className="text-gray-700">{m.email || m.user_id}</span>
            <div className="flex items-center gap-2">
              <select value={m.role} onChange={e => { updateMemberRole(projectId, m.id, e.target.value); fetch(); }} className="text-xs bg-white border border-gray-300 rounded px-1 py-0.5 text-gray-600">
                <option value="viewer">Viewer</option>
                <option value="editor">Editor</option>
                <option value="admin">Admin</option>
              </select>
              <button onClick={() => { removeMember(projectId, m.id); fetch(); }} className="text-xs text-red-400 hover:text-red-600">Remove</button>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

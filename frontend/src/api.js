const API_BASE = "/api";

// --- Auth ---

export async function getCurrentUser() {
  const res = await fetch(`${API_BASE}/auth/me`);
  if (!res.ok) return null;
  return res.json();
}

export async function logout() {
  await fetch(`${API_BASE}/auth/logout`, { method: "POST" });
}

// --- Jobs ---

export async function createJobFromURL(url, projectId = null, title = null, platforms = null, options = {}) {
  const form = new FormData();
  form.append("youtube_url", url);
  if (projectId) form.append("project_id", projectId);
  if (title) form.append("title", title);
  if (platforms) form.append("platforms", platforms);
  if (options.mode) form.append("mode", options.mode);
  if (options.manual_segments) form.append("manual_segments", JSON.stringify(options.manual_segments));
  if (options.system_prompt) form.append("system_prompt", options.system_prompt);
  if (options.min_clip_duration != null) form.append("min_clip_duration", options.min_clip_duration);
  if (options.max_clip_duration != null) form.append("max_clip_duration", options.max_clip_duration);
  const res = await fetch(`${API_BASE}/jobs`, { method: "POST", body: form });
  return res.json();
}

export async function createJobFromFile(file, projectId = null, title = null, platforms = null, options = {}) {
  const form = new FormData();
  form.append("file", file);
  if (projectId) form.append("project_id", projectId);
  if (title) form.append("title", title);
  if (platforms) form.append("platforms", platforms);
  if (options.mode) form.append("mode", options.mode);
  if (options.manual_segments) form.append("manual_segments", JSON.stringify(options.manual_segments));
  if (options.system_prompt) form.append("system_prompt", options.system_prompt);
  if (options.min_clip_duration != null) form.append("min_clip_duration", options.min_clip_duration);
  if (options.max_clip_duration != null) form.append("max_clip_duration", options.max_clip_duration);
  const res = await fetch(`${API_BASE}/jobs`, { method: "POST", body: form });
  return res.json();
}

export async function getJob(jobId) {
  const res = await fetch(`${API_BASE}/jobs/${jobId}`);
  return res.json();
}

export async function listJobs({ projectId, tagId, status, page = 1 } = {}) {
  const params = new URLSearchParams();
  if (projectId) params.set("project_id", projectId);
  if (tagId) params.set("tag", tagId);
  if (status) params.set("status", status);
  params.set("page", page);
  const res = await fetch(`${API_BASE}/jobs?${params}`);
  return res.json();
}

export async function updateJob(jobId, data) {
  const res = await fetch(`${API_BASE}/jobs/${jobId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  return res.json();
}

export async function assignOrphanJobs(projectId) {
  const res = await fetch(`${API_BASE}/jobs/assign-orphans`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ project_id: projectId }),
  });
  return res.json();
}

export async function deleteJob(jobId) {
  const res = await fetch(`${API_BASE}/jobs/${jobId}`, { method: "DELETE" });
  return res.json();
}

export async function retryJob(jobId) {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/retry`, { method: "POST" });
  return res.json();
}

export async function cancelJob(jobId) {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/cancel`, { method: "POST" });
  return res.json();
}

export function subscribeToJob(jobId, onEvent) {
  const es = new EventSource(`${API_BASE}/jobs/${jobId}/events`);

  es.addEventListener("progress", (e) =>
    onEvent("progress", JSON.parse(e.data)),
  );
  es.addEventListener("clip_ready", (e) =>
    onEvent("clip_ready", JSON.parse(e.data)),
  );
  es.addEventListener("complete", (e) => {
    onEvent("complete", JSON.parse(e.data));
    es.close();
  });
  es.addEventListener("error", (e) => {
    try {
      onEvent("error", JSON.parse(e.data));
    } catch {
      onEvent("error", { message: "Connection lost" });
    }
    es.close();
  });

  return es;
}

// --- Projects ---

export async function listProjects() {
  const res = await fetch(`${API_BASE}/projects`);
  return res.json();
}

export async function createProject(name, description = "") {
  const res = await fetch(`${API_BASE}/projects`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, description }),
  });
  return res.json();
}

export async function getProject(projectId) {
  const res = await fetch(`${API_BASE}/projects/${projectId}`);
  return res.json();
}

export async function updateProject(projectId, data) {
  const res = await fetch(`${API_BASE}/projects/${projectId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  return res.json();
}

export async function deleteProject(projectId) {
  const res = await fetch(`${API_BASE}/projects/${projectId}`, {
    method: "DELETE",
  });
  return res.json();
}

// --- Prompts ---

export async function listPromptVersions(projectId) {
  const res = await fetch(`${API_BASE}/projects/${projectId}/prompts`);
  return res.json();
}

export async function getLatestPrompt(projectId) {
  const res = await fetch(`${API_BASE}/projects/${projectId}/prompts/latest`);
  return res.json();
}

export async function getPromptVersion(projectId, version) {
  const res = await fetch(`${API_BASE}/projects/${projectId}/prompts/${version}`);
  return res.json();
}

// --- Tags ---

export async function listTags() {
  const res = await fetch(`${API_BASE}/tags`);
  return res.json();
}

export async function createTag(name, color = "#3b82f6") {
  const res = await fetch(`${API_BASE}/tags`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, color }),
  });
  return res.json();
}

export async function updateTag(tagId, data) {
  const res = await fetch(`${API_BASE}/tags/${tagId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  return res.json();
}

export async function deleteTag(tagId) {
  const res = await fetch(`${API_BASE}/tags/${tagId}`, { method: "DELETE" });
  return res.json();
}

export async function addTagToJob(jobId, tagId) {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/tags`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ tag_id: tagId }),
  });
  return res.json();
}

export async function removeTagFromJob(jobId, tagId) {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/tags/${tagId}`, {
    method: "DELETE",
  });
  return res.json();
}

// --- Admin ---

export async function listUsers(roleFilter = null) {
  const params = roleFilter ? `?role=${roleFilter}` : "";
  const res = await fetch(`${API_BASE}/admin/users${params}`);
  return res.json();
}

export async function updateUserRole(userId, role) {
  const res = await fetch(`${API_BASE}/admin/users/${userId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ role }),
  });
  return res.json();
}

export async function deleteUser(userId) {
  const res = await fetch(`${API_BASE}/admin/users/${userId}`, {
    method: "DELETE",
  });
  return res.json();
}

export async function getAdminStats() {
  const res = await fetch(`${API_BASE}/admin/stats`);
  return res.json();
}

const API_BASE = "/api";

import { putBlobWithProgress, refusalError } from "./uploadRequest";

// --- Auth ---

export async function getCurrentUser() {
  const res = await fetch(`${API_BASE}/auth/me`);
  if (!res.ok) return null;
  return res.json();
}

export async function logout() {
  await fetch(`${API_BASE}/auth/logout`, { method: "POST" });
}

export async function getUserStats() {
  const res = await fetch(`${API_BASE}/auth/stats`);
  if (!res.ok) throw new Error(`Failed to get user stats: ${res.status}`);
  return res.json();
}

// --- Jobs ---

/**
 * The fields every job carries, whatever its video came from.
 *
 * A job made from a link and a job made from an upload differ in one field and
 * agree on the other fifteen, so they share the form rather than each keeping
 * their own copy of the list for one of them to fall behind on.
 */
function jobForm(projectId, title, platforms, options = {}) {
  const form = new FormData();
  if (projectId) form.append("project_id", projectId);
  if (title) form.append("title", title);
  if (platforms) form.append("platforms", platforms);
  if (options.mode) form.append("mode", options.mode);
  if (options.manual_segments) form.append("manual_segments", JSON.stringify(options.manual_segments));
  if (options.system_prompt) form.append("system_prompt", options.system_prompt);
  if (options.user_prompt) form.append("user_prompt", options.user_prompt);
  if (options.min_clip_duration != null) form.append("min_clip_duration", options.min_clip_duration);
  if (options.max_clip_duration != null) form.append("max_clip_duration", options.max_clip_duration);
  if (options.caption_style) form.append("caption_style", options.caption_style);
  if (options.audio_config) form.append("audio_config", options.audio_config);
  if (options.overlay_config) form.append("overlay_config", options.overlay_config);
  if (options.story_config) form.append("story_config", options.story_config);
  if (options.title_prefix) form.append("title_prefix", options.title_prefix);
  if (options.force_transcribe) form.append("force_transcribe", "true");
  if (options.analysis_model) form.append("analysis_model", options.analysis_model);
  if (options.caption_language) form.append("caption_language", options.caption_language);
  return form;
}

async function postJob(form) {
  const res = await fetch(`${API_BASE}/jobs`, { method: "POST", body: form });
  // A refusal here used to be returned as if it were a job, so the caller
  // navigated to a job id of `undefined` and the user saw no reason why.
  if (!res.ok) throw refusalError(res.status, await res.text());
  return res.json();
}

export async function createJobFromURL(url, projectId = null, title = null, platforms = null, options = {}) {
  const form = jobForm(projectId, title, platforms, options);
  form.append("youtube_url", url);
  return postJob(form);
}

/**
 * Turn a video already uploaded in chunks into a job.
 *
 * No progress to report here: the bytes went up during the upload, and this
 * request carries nothing but the id of what is already on the server.
 */
export async function createJobFromUpload(uploadId, projectId = null, title = null, platforms = null, options = {}) {
  const form = jobForm(projectId, title, platforms, options);
  form.append("upload_id", uploadId);
  return postJob(form);
}

// --- Uploading a video in chunks ---
//
// A whole video cannot be sent in one request over the public site: Cloudflare
// refuses a body over 100 MB at its own edge. These four are the transport the
// chunking in `chunkedUpload.js` drives.

async function uploadJson(path, init) {
  const res = await fetch(`${API_BASE}${path}`, init);
  if (!res.ok) throw refusalError(res.status, await res.text());
  return res.status === 204 ? null : res.json();
}

export async function beginUpload(meta) {
  return uploadJson("/uploads", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(meta),
  });
}

export async function probeUpload(uploadId) {
  return uploadJson(`/uploads/${uploadId}`, { method: "GET" });
}

export async function sendUploadChunk(uploadId, offset, blob, { onProgress, signal } = {}) {
  return putBlobWithProgress(
    `${API_BASE}/uploads/${uploadId}?offset=${offset}`,
    blob,
    { onProgress, signal },
  );
}

export async function discardUpload(uploadId) {
  return uploadJson(`/uploads/${uploadId}`, { method: "DELETE" });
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

/**
 * Re-run a job as it was, or on a different analysis model.
 *
 * One call for both, because re-running a job in place is one behaviour and
 * the model is a parameter of it. With no model the job keeps the one it
 * recorded, and the server refuses if that model has since been withdrawn.
 */
export async function retryJob(jobId, analysisModel = null) {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/retry`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(analysisModel ? { analysis_model: analysisModel } : {}),
  });
  if (!res.ok) {
    const error = await res.json().catch(() => ({}));
    throw new Error(error.detail || `Failed to retry job: ${res.status}`);
  }
  return res.json();
}

/**
 * The models a job may be analysed with, and which one is the default.
 *
 * Fetched rather than listed here: a second copy would have to agree with the
 * server's, and this is the copy nobody would test.
 */
export async function listAnalysisModels() {
  const res = await fetch(`${API_BASE}/analysis-models`);
  if (!res.ok) throw new Error(`Failed to load analysis models: ${res.status}`);
  return res.json();
}

/**
 * The languages a job may caption in, and which one is the default.
 *
 * Fetched rather than listed here: a second copy would have to agree with the
 * server's, and this is the copy nobody would test.
 */
export async function listCaptionLanguages() {
  const res = await fetch(`${API_BASE}/caption-languages`);
  if (!res.ok) throw new Error(`Failed to load caption languages: ${res.status}`);
  return res.json();
}

export async function getJobPromptDetails(jobId) {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/prompt-details`);
  if (!res.ok) throw new Error(`Failed to load prompt: ${res.status}`);
  return res.json();
}

export async function retryJobWithPrompt(jobId, promptData) {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/retry-with-prompt`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(promptData),
  });
  if (!res.ok) {
    const error = await res.json();
    throw new Error(error.detail || `Failed to retry job: ${res.status}`);
  }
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

export async function listProjects({ tenantId, scope } = {}) {
  const params = new URLSearchParams();
  if (tenantId) params.set("tenant_id", tenantId);
  if (scope) params.set("scope", scope);
  const qs = params.toString();
  const res = await fetch(`${API_BASE}/projects${qs ? `?${qs}` : ""}`);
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

// --- Prompt Presets ---

export async function listPromptPresets() {
  const res = await fetch(`${API_BASE}/prompt-presets`);
  return res.json();
}

export async function createPromptPreset(name, description, userPrompt) {
  const res = await fetch(`${API_BASE}/prompt-presets`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, description, user_prompt: userPrompt }),
  });
  return res.json();
}

export async function updatePromptPreset(presetId, data) {
  const res = await fetch(`${API_BASE}/prompt-presets/${presetId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  return res.json();
}

export async function deletePromptPreset(presetId) {
  const res = await fetch(`${API_BASE}/prompt-presets/${presetId}`, { method: "DELETE" });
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

// --- Clip Library ---

export async function searchClips({ search, projectId, tagId, platform, dateFrom, dateTo, sortBy, sortOrder, page = 1, perPage = 20 } = {}) {
  const params = new URLSearchParams();
  if (search) params.set("search", search);
  if (projectId) params.set("project_id", projectId);
  if (tagId) params.set("tag_id", tagId);
  if (platform) params.set("platform", platform);
  if (dateFrom) params.set("date_from", dateFrom);
  if (dateTo) params.set("date_to", dateTo);
  if (sortBy) params.set("sort_by", sortBy);
  if (sortOrder) params.set("sort_order", sortOrder);
  params.set("page", page);
  params.set("per_page", perPage);
  const res = await fetch(`${API_BASE}/clip-library?${params}`);
  return res.json();
}

// --- Batch Download ---

export function getBatchDownloadUrl(jobId, { platforms, clipIndices } = {}) {
  const params = new URLSearchParams();
  if (platforms && platforms.length) params.set("platforms", platforms.join(","));
  if (clipIndices && clipIndices.length) params.set("clip_indices", clipIndices.join(","));
  const qs = params.toString();
  return `${API_BASE}/jobs/${jobId}/download${qs ? `?${qs}` : ""}`;
}

// --- Audio ---

export async function uploadAudio(projectId, file) {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`${API_BASE}/projects/${projectId}/audio`, { method: "POST", body: form });
  return res.json();
}

export async function listAudio(projectId) {
  const res = await fetch(`${API_BASE}/projects/${projectId}/audio`);
  return res.json();
}

export async function deleteAudio(audioId) {
  const res = await fetch(`${API_BASE}/audio/${audioId}`, { method: "DELETE" });
  return res.json();
}

// --- Overlays ---

export async function uploadOverlay(projectId, file, overlayType, duration = 2.0) {
  const form = new FormData();
  form.append("file", file);
  form.append("overlay_type", overlayType);
  form.append("duration", duration);
  const res = await fetch(`${API_BASE}/projects/${projectId}/overlays`, { method: "POST", body: form });
  return res.json();
}

export async function listOverlays(projectId) {
  const res = await fetch(`${API_BASE}/projects/${projectId}/overlays`);
  return res.json();
}

export async function deleteOverlay(overlayId) {
  const res = await fetch(`${API_BASE}/overlays/${overlayId}`, { method: "DELETE" });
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

// --- Templates ---

export async function listTemplates(projectId) {
  const res = await fetch(`${API_BASE}/projects/${projectId}/templates`);
  return res.json();
}

export async function createTemplate(projectId, data) {
  const res = await fetch(`${API_BASE}/projects/${projectId}/templates`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  return res.json();
}

export async function getTemplate(templateId) {
  const res = await fetch(`${API_BASE}/templates/${templateId}`);
  return res.json();
}

export async function updateTemplate(templateId, data) {
  const res = await fetch(`${API_BASE}/templates/${templateId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  return res.json();
}

export async function deleteTemplate(templateId) {
  const res = await fetch(`${API_BASE}/templates/${templateId}`, { method: "DELETE" });
  return res.json();
}

// --- Scene Detection ---

export async function getScenes(jobId) {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/scenes`);
  return res.json();
}

export async function detectScenes(jobId, { method = "adaptive", threshold, min_scene_len } = {}) {
  const body = { method };
  if (threshold != null) body.threshold = threshold;
  if (min_scene_len != null) body.min_scene_len = min_scene_len;
  const res = await fetch(`${API_BASE}/jobs/${jobId}/detect-scenes`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return res.json();
}

// --- Clip Deletion ---

export async function deleteClips(clipIds) {
  const res = await fetch(`${API_BASE}/clips/delete`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ clip_ids: clipIds }),
  });
  if (!res.ok) {
    const error = await res.json();
    throw new Error(error.detail || "Failed to delete clips");
  }
  return res.json();
}

// --- Clip Editing ---

export async function updateClip(clipId, data) {
  const res = await fetch(`${API_BASE}/clips/${clipId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  return res.json();
}

export async function trimClip(clipId, segments) {
  const res = await fetch(`${API_BASE}/clips/${clipId}/trim`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ segments }),
  });
  if (!res.ok) {
    const error = await res.json().catch(() => ({}));
    throw new Error(error.detail || "Could not save the clip");
  }
  return res.json();
}

export async function reCaptionClip(clipId, captionStyle) {
  const res = await fetch(`${API_BASE}/clips/${clipId}/re-caption`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ caption_style: captionStyle }),
  });
  return res.json();
}

export async function reExportClip(clipId, platforms) {
  const res = await fetch(`${API_BASE}/clips/${clipId}/re-export`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ platforms }),
  });
  return res.json();
}

/**
 * Cut a clip in two at a position on the rendered clip - seconds from the
 * start of the video the user is watching, not a moment in the source.
 */
export async function splitClip(clipId, clipOffset) {
  const res = await fetch(`${API_BASE}/clips/${clipId}/split`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ clip_offset: clipOffset }),
  });
  if (!res.ok) {
    const error = await res.json().catch(() => ({}));
    throw new Error(error.detail || "Could not split the clip");
  }
  return res.json();
}

export async function getClipTranscript(clipId) {
  const res = await fetch(`${API_BASE}/clips/${clipId}/transcript`);
  if (!res.ok) {
    const error = await res.json();
    throw new Error(error.detail || `Failed to load transcript: ${res.status}`);
  }
  return res.json();
}

export async function editClipTranscript(clipId, words) {
  const res = await fetch(`${API_BASE}/clips/${clipId}/edit-transcript`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ words }),
  });
  if (!res.ok) {
    const error = await res.json();
    throw new Error(error.detail || `Failed to save transcript: ${res.status}`);
  }
  return res.json();
}

export async function generateCaptionedEdit(clipId, versionName) {
  const res = await fetch(`${API_BASE}/clips/${clipId}/generate-captioned-edit`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ version_name: versionName }),
  });
  if (!res.ok) {
    const error = await res.json();
    throw new Error(error.detail || `Failed to generate captioned edit: ${res.status}`);
  }
  return res.json();
}

export async function getClipVersions(clipId) {
  const res = await fetch(`${API_BASE}/clips/${clipId}/versions`);
  if (!res.ok) throw new Error(`Failed to load versions: ${res.status}`);
  return res.json();
}

export async function setActiveVersion(clipId, versionName) {
  const res = await fetch(`${API_BASE}/clips/${clipId}/active-version`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ version_name: versionName }),
  });
  if (!res.ok) throw new Error(`Failed to set active version: ${res.status}`);
  return res.json();
}

export async function deleteVersion(clipId, versionName) {
  const res = await fetch(`${API_BASE}/clips/${clipId}/version/${encodeURIComponent(versionName)}`, {
    method: "DELETE",
  });
  if (!res.ok) {
    const error = await res.json();
    throw new Error(error.detail || `Failed to delete version: ${res.status}`);
  }
  return res.json();
}

export async function getClipVersionData(clipId, versionName) {
  const res = await fetch(`${API_BASE}/clips/${clipId}/version/${encodeURIComponent(versionName)}`);
  if (!res.ok) throw new Error(`Failed to load version data: ${res.status}`);
  return res.json();
}

export async function getClipCaptionStyle(clipId) {
  const res = await fetch(`${API_BASE}/clips/${clipId}/caption-style`);
  if (!res.ok) {
    throw new Error(`No caption style: ${res.status}`);
  }
  const data = await res.json();
  // Return both style and source
  return { style: data.caption_style, source: data.source };
}

export async function saveClipCaptionStyle(clipId, captionStyle) {
  const res = await fetch(`${API_BASE}/clips/${clipId}/caption-style`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ caption_style: captionStyle }),
  });
  if (!res.ok) {
    const error = await res.json();
    throw new Error(error.detail || `Failed to save caption style: ${res.status}`);
  }
  return res.json();
}

export function getSourceVideoUrl(jobId) {
  return `${API_BASE}/jobs/${jobId}/source-video`;
}

export function getThumbnailStripUrl(jobId, start, end, count = 10) {
  const params = new URLSearchParams({ start, end, count });
  return `${API_BASE}/jobs/${jobId}/thumbnail-strip?${params}`;
}

export async function mergeClips(options) {
  const res = await fetch(`${API_BASE}/clips/merge`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(options),
  });
  return res.json();
}
// --- Notifications / Webhooks ---

export async function getWebhook(projectId) {
  const res = await fetch(`${API_BASE}/projects/${projectId}/webhook`);
  return res.json();
}

export async function setWebhook(projectId, url) {
  const res = await fetch(`${API_BASE}/projects/${projectId}/webhook`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url }),
  });
  return res.json();
}

export async function deleteWebhook(projectId) {
  const res = await fetch(`${API_BASE}/projects/${projectId}/webhook`, { method: "DELETE" });
  return res.json();
}

// --- Transcript ---

export async function getTranscript(jobId) {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/transcript`);
  return res.json();
}

export async function updateTranscript(jobId, segments) {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/transcript`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ segments }),
  });
  return res.json();
}

// --- Video Preview ---

export async function getVideoPreview(url) {
  const res = await fetch(`${API_BASE}/video-preview`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url }),
  });
  return res.json();
}

// --- Translation ---

export async function translateJob(jobId, targetLanguage) {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/translate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ target_language: targetLanguage }),
  });
  return res.json();
}

// --- Watermarks ---

export async function getWatermark(projectId) {
  const res = await fetch(`${API_BASE}/projects/${projectId}/watermark`);
  return res.json();
}

export async function uploadWatermark(projectId, file, position = "bottom-right", opacity = 0.5) {
  const form = new FormData();
  form.append("file", file);
  form.append("position", position);
  form.append("opacity", opacity);
  const res = await fetch(`${API_BASE}/projects/${projectId}/watermark`, { method: "POST", body: form });
  return res.json();
}

export async function deleteWatermark(watermarkId) {
  const res = await fetch(`${API_BASE}/watermarks/${watermarkId}`, { method: "DELETE" });
  return res.json();
}

// --- Tenants ---

export async function createTenant(name) {
  const res = await fetch(`${API_BASE}/tenants`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });
  return res.json();
}

export async function listTenants() {
  const res = await fetch(`${API_BASE}/tenants`);
  return res.json();
}

export async function getTenant(tenantId) {
  const res = await fetch(`${API_BASE}/tenants/${tenantId}`);
  return res.json();
}

export async function updateTenant(tenantId, name) {
  const res = await fetch(`${API_BASE}/tenants/${tenantId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });
  return res.json();
}

export async function deleteTenant(tenantId) {
  const res = await fetch(`${API_BASE}/tenants/${tenantId}`, { method: "DELETE" });
  return res.json();
}

export async function inviteTenantMember(tenantId, email, role = "member") {
  const res = await fetch(`${API_BASE}/tenants/${tenantId}/members`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, role }),
  });
  return res.json();
}

export async function updateTenantMemberRole(tenantId, userId, role) {
  const res = await fetch(`${API_BASE}/tenants/${tenantId}/members/${userId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ role }),
  });
  return res.json();
}

export async function removeTenantMember(tenantId, userId) {
  const res = await fetch(`${API_BASE}/tenants/${tenantId}/members/${userId}`, { method: "DELETE" });
  return res.json();
}

export async function switchTenant(tenantId) {
  const res = await fetch(`${API_BASE}/tenants/${tenantId}/switch`, { method: "POST" });
  return res.json();
}

export async function clearActiveTenant() {
  const res = await fetch(`${API_BASE}/tenants/clear`, { method: "POST" });
  return res.json();
}

// --- Job Sharing ---

export async function shareJob(jobId) {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/share`, { method: "POST" });
  return res.json();
}

export async function unshareJob(jobId) {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/unshare`, { method: "POST" });
  return res.json();
}

// --- Batch Jobs ---

export async function createBatchJobs(projectId, urls, options = {}) {
  const res = await fetch(`${API_BASE}/jobs/batch`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ project_id: projectId, urls, ...options }),
  });
  return res.json();
}

// --- A/B Testing ---

export async function createABTest(source, promptVersionIds, projectId) {
  const res = await fetch(`${API_BASE}/jobs/ab-test`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source, prompt_version_ids: promptVersionIds, project_id: projectId }),
  });
  return res.json();
}

// --- Social Media ---

export async function listSocialAccounts() {
  const res = await fetch(`${API_BASE}/social/accounts`);
  return res.json();
}

export async function connectSocial(platform) {
  const res = await fetch(`${API_BASE}/social/connect/${platform}`, { method: "POST" });
  return res.json();
}

export async function disconnectSocial(accountId) {
  const res = await fetch(`${API_BASE}/social/accounts/${accountId}`, { method: "DELETE" });
  return res.json();
}

// --- Caption Suggestion ---

export async function suggestCaption(clipId, platform = "instagram") {
  const res = await fetch(`${API_BASE}/clips/${clipId}/suggest-caption`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ platform }),
  });
  return res.json();
}

// --- TTS ---

export async function listVoices() {
  const res = await fetch(`${API_BASE}/tts/voices`);
  return res.json();
}

export async function generateTTS(text, voiceId = "alloy") {
  const res = await fetch(`${API_BASE}/tts/generate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, voice_id: voiceId }),
  });
  return res.json();
}

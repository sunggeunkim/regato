const API_BASE = "/api";

export async function createJobFromURL(url) {
  const form = new FormData();
  form.append("youtube_url", url);
  const res = await fetch(`${API_BASE}/jobs`, {
    method: "POST",
    body: form,
  });
  return res.json();
}

export async function createJobFromFile(file) {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`${API_BASE}/jobs`, { method: "POST", body: form });
  return res.json();
}

export async function getJob(jobId) {
  const res = await fetch(`${API_BASE}/jobs/${jobId}`);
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

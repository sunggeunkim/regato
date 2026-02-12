import { useState, useEffect } from "react";
import { subscribeToJob } from "../api";

export function useSSE(jobId) {
  const [progress, setProgress] = useState(null);
  const [clips, setClips] = useState([]);
  const [status, setStatus] = useState("idle");
  const [error, setError] = useState(null);

  useEffect(() => {
    if (!jobId) return;
    setStatus("running");
    setProgress(null);
    setClips([]);
    setError(null);

    const es = subscribeToJob(jobId, (event, data) => {
      switch (event) {
        case "progress":
          setProgress(data);
          break;
        case "clip_ready":
          setClips((prev) => [...prev, data]);
          break;
        case "complete":
          setStatus("complete");
          break;
        case "error":
          setStatus("error");
          setError(data.message);
          break;
      }
    });

    return () => es.close();
  }, [jobId]);

  return { progress, clips, status, error };
}

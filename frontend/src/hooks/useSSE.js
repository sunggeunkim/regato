import { useState, useEffect, useRef } from "react";
import { subscribeToJob } from "../api";

export function useSSE(jobId, job = null) {
  const [progress, setProgress] = useState(null);
  const [clips, setClips] = useState([]);
  const [status, setStatus] = useState("idle");
  const [error, setError] = useState(null);
  const [stepTimes, setStepTimes] = useState({});
  const [jobStartTime, setJobStartTime] = useState(null);
  const lastStepRef = useRef(null);

  useEffect(() => {
    if (!jobId) return;

    // Skip SSE for finished jobs
    const isFinished = job && ["complete", "failed", "cancelled"].includes(job.status);
    if (isFinished) {
      setStatus("idle");
      setProgress(null);
      setClips([]);
      setError(null);
      setStepTimes({});
      setJobStartTime(null);
      lastStepRef.current = null;
      return;
    }

    setStatus("running");
    setProgress(null);
    setClips([]);
    setError(null);
    setStepTimes({});
    setJobStartTime(null);
    lastStepRef.current = null;

    const es = subscribeToJob(jobId, (event, data) => {
      switch (event) {
        case "progress": {
          const now = Date.now();
          setProgress(data);

          // Track job start time
          setJobStartTime((prev) => prev || now);

          // Track step transitions
          if (data.step && data.step !== lastStepRef.current) {
            const prevStep = lastStepRef.current;
            lastStepRef.current = data.step;

            setStepTimes((prev) => {
              const updated = { ...prev };
              // End previous step
              if (prevStep && updated[prevStep] && !updated[prevStep].end) {
                updated[prevStep] = { ...updated[prevStep], end: now };
              }
              // Start new step
              if (!updated[data.step]) {
                updated[data.step] = { start: now, end: null };
              }
              return updated;
            });
          }
          break;
        }
        case "clip_ready":
          setClips((prev) => [...prev, data]);
          break;
        case "complete": {
          const now = Date.now();
          setStatus("complete");
          // End the last step
          setStepTimes((prev) => {
            const last = lastStepRef.current;
            if (last && prev[last] && !prev[last].end) {
              return { ...prev, [last]: { ...prev[last], end: now } };
            }
            return prev;
          });
          break;
        }
        case "error":
          setStatus("error");
          setError(data.message);
          break;
      }
    });

    return () => es.close();
  }, [jobId, job?.status]);

  return { progress, clips, status, error, stepTimes, jobStartTime };
}

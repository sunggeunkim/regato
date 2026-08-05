import { useState, useEffect, useRef } from "react";
import { subscribeToJob } from "../api";

const STATUS_TO_STEP = {
  downloading: "download",
  waiting_for_gpu: "transcribe",
  transcribing: "transcribe",
  analyzing: "analyze",
  // No run reports "extracting" any more - the cut and the crop are one
  // step. A job left in that status by an older build still points at it.
  extracting: "crop",
  cropping: "crop",
  captioning: "caption",
  exporting: "export",
};

export function useSSE(jobId, job = null) {
  const [progress, setProgress] = useState(null);
  const [clips, setClips] = useState([]);
  const [status, setStatus] = useState("idle");
  const [error, setError] = useState(null);
  const [stepTimes, setStepTimes] = useState({});
  const [jobStartTime, setJobStartTime] = useState(null);
  const [videoDuration, setVideoDuration] = useState(null);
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
      setVideoDuration(null);
      lastStepRef.current = null;
      return;
    }

    setStatus("running");
    setProgress(null);
    setClips([]);
    setError(null);
    setStepTimes({});
    setJobStartTime(null);
    setVideoDuration(null);
    lastStepRef.current = null;

    // Initialize stepTimes from job status if job is already running
    if (job && !["complete", "failed", "cancelled"].includes(job.status)) {
      const currentStep = STATUS_TO_STEP[job.status];
      if (currentStep) {
        const now = Date.now();
        setStepTimes({ [currentStep]: { start: now, end: null } });
        setJobStartTime(job.started_at ? new Date(job.started_at).getTime() : now);
        lastStepRef.current = currentStep;
      }
    }

    const es = subscribeToJob(jobId, (event, data) => {
      switch (event) {
        case "progress": {
          const now = Date.now();
          setProgress(data);

          // Track job start time
          setJobStartTime((prev) => prev || now);

          // Capture video duration if provided
          if (data.video_duration) {
            setVideoDuration(data.video_duration);
          }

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

  return { progress, clips, status, error, stepTimes, jobStartTime, videoDuration };
}

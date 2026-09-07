import { useState, useRef, useEffect } from "react";
import {
  createJobFromURL,
  createJobFromUpload,
  beginUpload,
  probeUpload,
  sendUploadChunk,
  discardUpload,
  getLatestPrompt,
  listPromptVersions,
  listPromptPresets,
  listAnalysisModels,
  listCaptionLanguages,
  createPromptPreset,
  deletePromptPreset,
  listAudio,
  listOverlays,
  listTemplates,
  createTemplate,
} from "../api";
import { pickerStartsOn } from "../analysisModel";
import { runChunkedUpload, resumeKey, forgetUpload } from "../chunkedUpload";
import { uploadStore } from "../uploadStore";
import CaptionStyleEditor from "./CaptionStyleEditor";
import TemplateSelector from "./TemplateSelector";
import { DEFAULT_CAPTION_STYLE } from "../captionStyle";
import {
  activeSource,
  canSubmit,
  emptySource,
  fileChipLabel,
  fileRefusalReason,
  urlLocked,
  withFile,
  withoutFile,
} from "../uploadSource";

//: How the chunking reaches the server. Named here rather than inside the
//: component so it is one object rather than a new one per render.
const UPLOAD_TRANSPORT = {
  begin: beginUpload,
  probe: probeUpload,
  send: sendUploadChunk,
  discard: discardUpload,
};

const ALL_PLATFORMS = [
  { key: "instagram", label: "Instagram" },
  { key: "youtube", label: "YouTube" },
  { key: "tiktok", label: "TikTok" },
];

export default function UploadForm({ onJobCreated, disabled, projectId = null }) {
  // The job's source: a YouTube URL or a chosen file, never both. The rules
  // live in uploadSource.js; this component only holds the state.
  const [source, setSource] = useState(emptySource());
  const [title, setTitle] = useState("");
  const [platforms, setPlatforms] = useState(["universal"]);
  const [useUniversalExport, setUseUniversalExport] = useState(true);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [dragOver, setDragOver] = useState(false);
  // Fraction of the file sent, or null when no upload is in flight.
  const [uploadProgress, setUploadProgress] = useState(null);
  const fileInputRef = useRef(null);
  const abortRef = useRef(null);

  // Mode: "ai" | "manual" | "scene" | "story"
  const [mode, setMode] = useState("ai");

  // AI/Scene mode state
  const [systemPrompt, setSystemPrompt] = useState("");
  const [userPrompt, setUserPrompt] = useState("");
  const [minDuration, setMinDuration] = useState(30);
  const [maxDuration, setMaxDuration] = useState(60);
  const [promptVersions, setPromptVersions] = useState([]);
  const [showPromptEditor, setShowPromptEditor] = useState(false);

  // Which model reads the transcript and picks the clips. The catalogue comes
  // from the server rather than being listed here, so there is only ever one
  // list and one default.
  const [analysisModels, setAnalysisModels] = useState([]);
  const [analysisModel, setAnalysisModel] = useState("");
  // Kept because a template applied later has to be checked against the same
  // catalogue, and the mount effect has long since run by then.
  const [catalogueDefault, setCatalogueDefault] = useState("");

  // Prompt presets
  const [promptPresets, setPromptPresets] = useState([]);
  const [showPresets, setShowPresets] = useState(false);
  const [savingPreset, setSavingPreset] = useState(false);

  // Story mode state
  const [storyMinDuration, setStoryMinDuration] = useState(60);
  const [storyMaxDuration, setStoryMaxDuration] = useState(180);

  // Title prefix (all modes)
  const [titlePrefix, setTitlePrefix] = useState("");

  // Transcribe this video again instead of reusing a transcript stored for it
  const [forceTranscribe, setForceTranscribe] = useState(false);

  // Manual mode state
  const [segments, setSegments] = useState([{ start: "", end: "", title: "" }]);

  // Caption mode: "default" | "custom" | "none"
  const [captionMode, setCaptionMode] = useState("default");
  const [captionStyle, setCaptionStyle] = useState({ ...DEFAULT_CAPTION_STYLE });
  const [captionLanguages, setCaptionLanguages] = useState([]);
  const [captionLanguage, setCaptionLanguage] = useState("");
  const [captionLanguageDefault, setCaptionLanguageDefault] = useState("");

  // Audio config (project-level tracks)
  const [audioTracks, setAudioTracks] = useState([]);
  const [audioTrackId, setAudioTrackId] = useState("");
  const [audioVolume, setAudioVolume] = useState(15);
  const [audioFadeIn, setAudioFadeIn] = useState(1.0);
  const [audioFadeOut, setAudioFadeOut] = useState(1.0);

  // Overlay config (project-level overlays)
  const [overlaysList, setOverlaysList] = useState([]);
  const [introOverlayId, setIntroOverlayId] = useState("");
  const [introDuration, setIntroDuration] = useState(2.0);
  const [outroOverlayId, setOutroOverlayId] = useState("");
  const [outroDuration, setOutroDuration] = useState(3.0);

  // Template save
  const [savingTemplate, setSavingTemplate] = useState(false);
  const [templateSaved, setTemplateSaved] = useState(false);

  // Load prompt presets
  useEffect(() => {
    listPromptPresets()
      .then((data) => setPromptPresets(data.presets || []))
      .catch(() => {});
  }, []);

  useEffect(() => {
    listAnalysisModels()
      .then((data) => {
        setAnalysisModels(data.models || []);
        setCatalogueDefault(data.default || "");
        // Whatever has already been chosen wins - a template may have loaded
        // before this resolved - but only if the catalogue still offers it.
        setAnalysisModel((current) =>
          pickerStartsOn(current, data.models || [], data.default),
        );
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    listCaptionLanguages()
      .then((data) => {
        setCaptionLanguages(data.languages || []);
        setCaptionLanguageDefault(data.default || "");
        setCaptionLanguage((current) =>
          pickerStartsOn(current, data.languages || [], data.default),
        );
      })
      .catch(() => {});
  }, []);

  // Load latest prompt, version history, audio tracks, and overlays when projectId changes
  useEffect(() => {
    if (!projectId) return;
    getLatestPrompt(projectId).then((data) => {
      setSystemPrompt(data.system_prompt);
      setUserPrompt(data.user_prompt || "");
      setMinDuration(data.min_clip_duration);
      setMaxDuration(data.max_clip_duration);
    });
    listPromptVersions(projectId).then((data) => {
      setPromptVersions(data.prompts || []);
    });
    listAudio(projectId).then((data) => {
      setAudioTracks(data.tracks || []);
    });
    listOverlays(projectId).then((data) => {
      setOverlaysList(data.overlays || []);
    });
  }, [projectId]);

  const togglePlatform = (key) => {
    setPlatforms((prev) =>
      prev.includes(key) ? prev.filter((p) => p !== key) : [...prev, key]
    );
  };

  const toggleUniversalExport = () => {
    setUseUniversalExport((prev) => {
      if (!prev) {
        setPlatforms(["universal"]);
      } else {
        setPlatforms(["instagram", "youtube", "tiktok"]);
      }
      return !prev;
    });
  };

  const platformsStr = platforms.join(",");

  // Segment helpers
  const addSegment = () =>
    setSegments([...segments, { start: "", end: "", title: "" }]);
  const removeSegment = (i) =>
    setSegments(segments.filter((_, idx) => idx !== i));
  const updateSegment = (i, field, value) => {
    const updated = [...segments];
    updated[i] = { ...updated[i], [field]: value };
    setSegments(updated);
  };

  const buildOptions = () => {
    const options = { mode };
    if (mode === "manual") {
      options.manual_segments = segments
        .filter((s) => s.start !== "" && s.end !== "")
        .map((s) => ({
          start: parseFloat(s.start),
          end: parseFloat(s.end),
          title: s.title || undefined,
        }));
    }
    // Manual mode runs no analysis, so it sends no model.
    if (mode !== "manual" && analysisModel) {
      options.analysis_model = analysisModel;
    }
    if (mode === "ai" || mode === "scene") {
      options.system_prompt = systemPrompt;
      options.min_clip_duration = minDuration;
      options.max_clip_duration = maxDuration;
    } else if (mode === "story") {
      options.story_config = JSON.stringify({
        min_duration: storyMinDuration,
        max_duration: storyMaxDuration,
      });
      if (systemPrompt) options.system_prompt = systemPrompt;
      // Story durations travel only in story_config. Sending them as
      // min/max_clip_duration too would write them into the project's prompt
      // history, which is what pre-fills the AI-mode duration boxes.
    }
    if ((mode === "ai" || mode === "scene" || mode === "story") && userPrompt.trim()) {
      options.user_prompt = userPrompt.trim();
    }
    if (titlePrefix.trim()) {
      options.title_prefix = titlePrefix.trim();
    }
    if (forceTranscribe) {
      options.force_transcribe = true;
    }
    if (captionMode === "custom") {
      options.caption_style = JSON.stringify(captionStyle);
    } else if (captionMode === "none") {
      options.caption_style = JSON.stringify({ disabled: true });
    }
    if (captionMode !== "none" && captionLanguage) {
      options.caption_language = captionLanguage;
    }
    if (audioTrackId) {
      options.audio_config = JSON.stringify({
        audio_track_id: audioTrackId,
        volume: audioVolume / 100,
        fade_in_seconds: audioFadeIn,
        fade_out_seconds: audioFadeOut,
      });
    }
    if (introOverlayId || outroOverlayId) {
      options.overlay_config = JSON.stringify({
        intro_overlay_id: introOverlayId || null,
        intro_duration: introDuration,
        outro_overlay_id: outroOverlayId || null,
        outro_duration: outroDuration,
      });
    }
    return options;
  };

  const submittable = canSubmit({
    source,
    mode,
    segments,
    platformCount: platforms.length,
    busy: loading || disabled,
  });

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!submittable) return;
    setError(null);
    setLoading(true);
    try {
      let result;
      if (activeSource(source) === "file") {
        const controller = new AbortController();
        abortRef.current = controller;
        setUploadProgress(0);
        // The video goes up in pieces: a whole one cannot cross the public
        // site in a single request. Only once every byte is on the server does
        // it become a job.
        const { uploadId } = await runChunkedUpload(source.file, {
          projectId,
          api: UPLOAD_TRANSPORT,
          store: uploadStore,
          onProgress: setUploadProgress,
          signal: controller.signal,
        });
        result = await createJobFromUpload(uploadId, projectId, title.trim() || null, platformsStr, buildOptions());
        // Only now is the transfer over. Forgetting it any earlier would make
        // a job creation that failed cost the whole upload again.
        forgetUpload(source.file, projectId, uploadStore);
      } else {
        result = await createJobFromURL(source.url.trim(), projectId, title.trim() || null, platformsStr, buildOptions());
      }
      onJobCreated(result.job_id);
      setSource(emptySource());
      setTitle("");
    } catch (err) {
      // A paused upload is the user changing their mind, not a failure. The
      // bytes already sent stay on the server, so pressing Create Clips again
      // carries on rather than starting over.
      if (err?.name !== "AbortError") {
        console.error("Failed to create job:", err);
        setError(err?.message || "Failed to create job");
      }
    } finally {
      setLoading(false);
      setUploadProgress(null);
      abortRef.current = null;
    }
  };

  // Selecting a file only chooses it - the one submit button starts the job,
  // so the options below still apply to an upload.
  const chooseFile = (file) => {
    if (!file) return;
    const refusal = fileRefusalReason(file);
    // Said out loud rather than ignored: a drop that does nothing at all
    // reads as the page being broken.
    setError(refusal);
    if (!refusal) setSource((prev) => withFile(prev, file));
  };

  // Removing the chosen file gives up on its transfer too: the bytes on the
  // server are of a video nobody is uploading any more.
  const forgetFile = () => {
    const remembered = source.file && uploadStore.get(resumeKey(source.file, projectId));
    if (remembered?.uploadId) {
      uploadStore.remove(resumeKey(source.file, projectId));
      discardUpload(remembered.uploadId).catch(() => {});
    }
    setSource(withoutFile(source));
    setError(null);
  };

  const handleDrop = (e) => {
    // Always, before anything else. A drop the page does not claim is one the
    // browser handles by navigating to the file, which throws away the whole
    // form - and that is what happens on any part of this area that is not a
    // drop target, including the chip shown once a file is chosen.
    e.preventDefault();
    setDragOver(false);
    if (loading || disabled) return;
    chooseFile(e.dataTransfer.files[0]);
  };

  const handleLoadVersion = (e) => {
    const ver = parseInt(e.target.value);
    const pv = promptVersions.find((p) => p.version === ver);
    if (pv) {
      setSystemPrompt(pv.system_prompt);
      setUserPrompt(pv.user_prompt || "");
      setMinDuration(pv.min_clip_duration);
      setMaxDuration(pv.max_clip_duration);
    }
  };

  const handleLoadTemplate = (template) => {
    if (template.platforms) {
      setPlatforms(template.platforms);
      setUseUniversalExport(template.platforms.includes("universal"));
    }
    if (template.mode) setMode(template.mode);
    if (template.min_clip_duration) setMinDuration(template.min_clip_duration);
    // Through the same check, because a template outlives the catalogue it was
    // saved against. Taking a withdrawn id at face value would leave the box
    // showing one model and the form holding another, and the refusal would
    // only arrive after the whole upload had finished.
    if (template.analysis_model) {
      setAnalysisModel(
        pickerStartsOn(template.analysis_model, analysisModels, catalogueDefault),
      );
    }
    if (template.max_clip_duration) setMaxDuration(template.max_clip_duration);
    if (template.caption_style) {
      if (template.caption_style.disabled) setCaptionMode("none");
      else { setCaptionMode("custom"); setCaptionStyle(template.caption_style); }
    } else setCaptionMode("default");
    if (template.caption_language) {
      setCaptionLanguage(
        pickerStartsOn(template.caption_language, captionLanguages, captionLanguageDefault),
      );
    }
    if (template.audio_config) {
      setAudioTrackId(template.audio_config.audio_track_id || "");
      setAudioVolume(Math.round((template.audio_config.volume || 0.15) * 100));
      setAudioFadeIn(template.audio_config.fade_in_seconds || 1.0);
      setAudioFadeOut(template.audio_config.fade_out_seconds || 1.0);
    }
    if (template.overlay_config) {
      setIntroOverlayId(template.overlay_config.intro_overlay_id || "");
      setIntroDuration(template.overlay_config.intro_duration || 2.0);
      setOutroOverlayId(template.overlay_config.outro_overlay_id || "");
      setOutroDuration(template.overlay_config.outro_duration || 3.0);
    }
  };

  const handleSavePreset = async () => {
    const name = prompt("Save as preset - enter a name:");
    if (!name || !name.trim()) return;
    setSavingPreset(true);
    await createPromptPreset(name.trim(), "", userPrompt.trim());
    const data = await listPromptPresets();
    setPromptPresets(data.presets || []);
    setSavingPreset(false);
  };

  const handleDeletePreset = async (presetId) => {
    await deletePromptPreset(presetId);
    const data = await listPromptPresets();
    setPromptPresets(data.presets || []);
  };

  const handleSaveTemplate = async () => {
    const name = prompt("Template name:");
    if (!name || !name.trim()) return;
    setSavingTemplate(true);
    setTemplateSaved(false);
    let cs = captionMode === "custom" ? JSON.stringify(captionStyle) : captionMode === "none" ? JSON.stringify({ disabled: true }) : null;
    let ac = audioTrackId ? JSON.stringify({ audio_track_id: audioTrackId, volume: audioVolume / 100, fade_in_seconds: audioFadeIn, fade_out_seconds: audioFadeOut }) : null;
    let oc = (introOverlayId || outroOverlayId) ? JSON.stringify({ intro_overlay_id: introOverlayId || null, intro_duration: introDuration, outro_overlay_id: outroOverlayId || null, outro_duration: outroDuration }) : null;
    await createTemplate(projectId, { name: name.trim(), platforms: platforms.join(","), mode, caption_style: cs, audio_config: ac, overlay_config: oc, min_clip_duration: minDuration, max_clip_duration: maxDuration, analysis_model: analysisModel || undefined, caption_language: captionLanguage || undefined });
    setSavingTemplate(false);
    setTemplateSaved(true);
    setTimeout(() => setTemplateSaved(false), 3000);
  };

  // Called from the AI, scene and story blocks alike. Scene mode has no prompt
  // editor to hide this in, and one choice is meant to cover all three modes,
  // so it sits at the top level rather than behind a toggle.
  const renderModelPicker = () => {
    if (!analysisModels.length) return null;
    const chosen = analysisModels.find((m) => m.id === analysisModel);
    return (
      <div className="space-y-1">
        <div className="flex items-center gap-3">
          <label htmlFor="analysis-model" className="text-sm text-gray-500">
            AI model for analysis:
          </label>
          <select
            id="analysis-model"
            value={analysisModel}
            onChange={(e) => setAnalysisModel(e.target.value)}
            disabled={loading || disabled}
            className="bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 focus:outline-none focus:border-blue-500 disabled:opacity-50"
          >
            {analysisModels.map((m) => (
              <option key={m.id} value={m.id}>{m.label}</option>
            ))}
          </select>
        </div>
        {/* The id, not just the label: "Fast" is our word for it, and the
            model's own name is what anybody comparing notes or reading the
            docs will be looking for. Rendered from `chosen.id` rather than
            written into the blurb, so the name has one source. */}
        {chosen && (
          <p className="text-xs text-gray-400">
            <span className="font-mono">{chosen.id}</span> - {chosen.blurb}
          </p>
        )}
      </div>
    );
  };

  const renderCustomInstructions = () => (
    <div className="space-y-2">
      <div className="flex items-center gap-2">
        <span className="text-sm text-gray-500">Custom instructions:</span>
        {promptPresets.length > 0 && (
          <button type="button" onClick={() => setShowPresets(!showPresets)} className="text-xs text-blue-600 hover:text-blue-700">
            {showPresets ? "Hide presets" : "Use preset"}
          </button>
        )}
      </div>
      {showPresets && promptPresets.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {promptPresets.map((preset) => (
            <span key={preset.id} className="inline-flex items-center gap-1">
              <button type="button" onClick={() => { setUserPrompt(preset.user_prompt); setShowPresets(false); }} className="text-xs bg-blue-50 hover:bg-blue-100 text-blue-700 px-2 py-1 rounded transition-colors" title={preset.description || preset.user_prompt}>
                {preset.name}
              </button>
              <button type="button" onClick={() => handleDeletePreset(preset.id)} className="text-xs text-gray-300 hover:text-red-500" title="Delete preset">x</button>
            </span>
          ))}
        </div>
      )}
      <textarea value={userPrompt} onChange={(e) => setUserPrompt(e.target.value)} rows={3} maxLength={2000} disabled={loading || disabled} className="w-full text-sm bg-white border border-gray-300 rounded-lg px-3 py-2 text-gray-900 placeholder-gray-400 focus:outline-none focus:border-blue-500 disabled:opacity-50 resize-y" placeholder='e.g., "Focus on funny moments" or "Avoid sponsorship segments"' />
      <div className="flex items-center justify-between">
        <p className="text-xs text-gray-400">Additional instructions for AI clip selection ({userPrompt.length}/2000)</p>
        {userPrompt.trim() && (
          <button type="button" onClick={handleSavePreset} disabled={savingPreset} className="text-xs text-gray-500 hover:text-blue-600 disabled:opacity-50">
            {savingPreset ? "Saving..." : "Save as preset"}
          </button>
        )}
      </div>
    </div>
  );

  return (
    <div className="space-y-4">
      {projectId && <TemplateSelector projectId={projectId} onSelect={handleLoadTemplate} />}

      {/* Mode Toggle */}
      <div className="flex items-center gap-3">
        <span className="text-sm text-gray-500">Mode:</span>
        <button type="button" onClick={() => setMode("ai")} className={`text-sm px-3 py-1 rounded-full transition-colors ${mode === "ai" ? "bg-blue-600 text-white" : "bg-gray-200 text-gray-600 hover:bg-gray-300"}`}>
          AI Selection
        </button>
        <button type="button" onClick={() => setMode("manual")} className={`text-sm px-3 py-1 rounded-full transition-colors ${mode === "manual" ? "bg-blue-600 text-white" : "bg-gray-200 text-gray-600 hover:bg-gray-300"}`}>
          Manual Clips
        </button>
        <button type="button" onClick={() => setMode("scene")} className={`text-sm px-3 py-1 rounded-full transition-colors ${mode === "scene" ? "bg-teal-600 text-white" : "bg-gray-200 text-gray-600 hover:bg-gray-300"}`}>
          Scene Detection
        </button>
        <button type="button" onClick={() => setMode("story")} className={`text-sm px-3 py-1 rounded-full transition-colors ${mode === "story" ? "bg-purple-600 text-white" : "bg-gray-200 text-gray-600 hover:bg-gray-300"}`}>
          Story Mode
        </button>
      </div>

      <form onSubmit={handleSubmit} className="space-y-3">
        <div className="flex gap-3">
          <input type="text" value={source.url} onChange={(e) => setSource({ ...source, url: e.target.value })} placeholder="Paste a YouTube URL..." disabled={loading || disabled || urlLocked(source)} className="flex-1 bg-white border border-gray-300 rounded-lg px-4 py-3 text-gray-900 placeholder-gray-400 focus:outline-none focus:border-blue-500 disabled:opacity-50" />
          <button
            type="submit"
            disabled={!submittable}
            className="bg-blue-600 hover:bg-blue-700 disabled:bg-gray-200 disabled:text-gray-400 text-white font-medium px-6 py-3 rounded-lg transition-colors"
            title="Process this video and automatically generate short-form clips"
          >
            {loading ? "Processing..." : "Create Clips"}
          </button>
        </div>

        {/* File source: a visible peer of the URL, directly below it. The drag
            handlers sit on the wrapper rather than the empty-state zone, so a
            drop onto the chip replaces the file instead of navigating the
            browser away from the half-filled form. */}
        <div
          onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
          onDragLeave={() => setDragOver(false)}
          onDrop={handleDrop}
        >
        {source.file ? (
          <div className="flex items-center gap-3 border border-gray-300 rounded-lg px-4 py-3">
            <span className="text-sm text-gray-700 truncate">{fileChipLabel(source.file)}</span>
            {uploadProgress !== null ? (
              <div className="flex items-center gap-3 flex-1 min-w-0">
                <div className="flex-1 h-2 bg-gray-200 rounded-full overflow-hidden">
                  <div className="h-full bg-blue-600 rounded-full transition-all" style={{ width: `${Math.round(uploadProgress * 100)}%` }} />
                </div>
                <span className="text-xs text-gray-500 w-9 text-right">{Math.round(uploadProgress * 100)}%</span>
                <button type="button" onClick={() => abortRef.current?.abort()} className="text-sm text-red-500 hover:text-red-600">
                  Cancel
                </button>
              </div>
            ) : (
              <button type="button" onClick={() => forgetFile()} className="ml-auto text-gray-400 hover:text-red-500" title="Remove file">
                ✕
              </button>
            )}
          </div>
        ) : (
          <div
            onClick={() => fileInputRef.current?.click()}
            className={`border-2 border-dashed rounded-lg px-4 py-3 text-center cursor-pointer transition-colors ${dragOver ? "border-blue-500 bg-blue-500/10" : "border-gray-300 hover:border-gray-400"} ${disabled || loading ? "opacity-50" : ""}`}
          >
            <p className="text-sm text-gray-500">{dragOver ? "Drop video here" : "...or upload a video file (drag & drop or click to browse)"}</p>
            <input ref={fileInputRef} type="file" accept="video/*" disabled={loading || disabled} className="hidden" onChange={(e) => { chooseFile(e.target.files[0]); e.target.value = ""; }} />
          </div>
        )}
        </div>

        {error && <p className="text-sm text-red-600">{error}</p>}
        <input type="text" value={titlePrefix} onChange={(e) => setTitlePrefix(e.target.value)} placeholder="Title prefix (optional, prepended to auto-detected title)" maxLength={200} disabled={loading || disabled} className="w-full bg-white border border-gray-300 rounded-lg px-4 py-2 text-sm text-gray-900 placeholder-gray-400 focus:outline-none focus:border-blue-500 disabled:opacity-50" />
        <input type="text" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Title (optional, auto-detected for YouTube)" disabled={loading || disabled} className="w-full bg-white border border-gray-300 rounded-lg px-4 py-2 text-sm text-gray-900 placeholder-gray-400 focus:outline-none focus:border-blue-500 disabled:opacity-50" />

        {/* Manual Mode */}
        {mode === "manual" && (
          <div className="border border-gray-200 rounded-lg p-3 space-y-2">
            <p className="text-sm text-gray-500">Define clip time ranges (in seconds):</p>
            {segments.map((seg, i) => (
              <div key={i} className="flex items-center gap-2">
                <input type="number" placeholder="Start (s)" value={seg.start} onChange={(e) => updateSegment(i, "start", e.target.value)} step="0.1" min="0" disabled={loading || disabled} className="w-28 bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 placeholder-gray-400 focus:outline-none focus:border-blue-500 disabled:opacity-50" />
                <span className="text-gray-400 text-sm">to</span>
                <input type="number" placeholder="End (s)" value={seg.end} onChange={(e) => updateSegment(i, "end", e.target.value)} step="0.1" min="0" disabled={loading || disabled} className="w-28 bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 placeholder-gray-400 focus:outline-none focus:border-blue-500 disabled:opacity-50" />
                <input type="text" placeholder="Title (optional)" value={seg.title} onChange={(e) => updateSegment(i, "title", e.target.value)} disabled={loading || disabled} className="flex-1 bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 placeholder-gray-400 focus:outline-none focus:border-blue-500 disabled:opacity-50" />
                {segments.length > 1 && <button type="button" onClick={() => removeSegment(i)} className="text-red-400 hover:text-red-600 text-sm">Remove</button>}
              </div>
            ))}
            <button type="button" onClick={addSegment} className="text-sm text-blue-600 hover:text-blue-700">+ Add segment</button>
          </div>
        )}

        {/* AI Mode */}
        {mode === "ai" && (
          <div className="space-y-2">
            <div className="flex items-center gap-3">
              <span className="text-sm text-gray-500">Clip duration:</span>
              <input type="number" value={minDuration} onChange={(e) => setMinDuration(parseInt(e.target.value) || 0)} min="5" max="300" disabled={loading || disabled} className="w-20 bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 focus:outline-none focus:border-blue-500 disabled:opacity-50" />
              <span className="text-gray-400 text-sm">to</span>
              <input type="number" value={maxDuration} onChange={(e) => setMaxDuration(parseInt(e.target.value) || 0)} min="10" max="600" disabled={loading || disabled} className="w-20 bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 focus:outline-none focus:border-blue-500 disabled:opacity-50" />
              <span className="text-sm text-gray-400">seconds</span>
            </div>
            <button type="button" onClick={() => setShowPromptEditor(!showPromptEditor)} className="text-sm text-blue-600 hover:text-blue-700">
              {showPromptEditor ? "Hide" : "Edit"} AI prompt
              {promptVersions.length > 0 && <span className="text-gray-400 ml-1">(v{promptVersions[0]?.version || 0})</span>}
            </button>
            {showPromptEditor && (
              <div className="space-y-2 border border-gray-200 rounded-lg p-3">
                {promptVersions.length > 0 && (
                  <div className="flex items-center gap-2">
                    <span className="text-sm text-gray-500">Load version:</span>
                    <select onChange={handleLoadVersion} defaultValue="" className="text-sm bg-white border border-gray-300 rounded px-2 py-1 text-gray-700 focus:outline-none focus:border-blue-500">
                      <option value="" disabled>Select version...</option>
                      {promptVersions.map((pv) => <option key={pv.version} value={pv.version}>v{pv.version} ({new Date(pv.created_at).toLocaleDateString()})</option>)}
                    </select>
                  </div>
                )}
                <textarea value={systemPrompt} onChange={(e) => setSystemPrompt(e.target.value)} rows={10} disabled={loading || disabled} className="w-full text-sm font-mono bg-white border border-gray-300 rounded-lg px-3 py-2 text-gray-900 placeholder-gray-400 focus:outline-none focus:border-blue-500 disabled:opacity-50 resize-y" placeholder="System prompt for AI analysis..." />
                <p className="text-xs text-gray-400">Use {"{min_duration}"} and {"{max_duration}"} as placeholders for clip duration values.</p>
              </div>
            )}
            {renderModelPicker()}
            {renderCustomInstructions()}
          </div>
        )}

        {/* Scene Mode */}
        {mode === "scene" && (
          <div className="space-y-2">
            <div className="border border-teal-100 bg-teal-50 rounded-lg p-3">
              <p className="text-sm text-teal-700">Scene detection mode: The video will be analyzed to detect scene changes, then AI will select the best scenes as clips.</p>
            </div>
            <div className="flex items-center gap-3">
              <span className="text-sm text-gray-500">Clip duration:</span>
              <input type="number" value={minDuration} onChange={(e) => setMinDuration(parseInt(e.target.value) || 0)} min="5" max="300" disabled={loading || disabled} className="w-20 bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 focus:outline-none focus:border-teal-500 disabled:opacity-50" />
              <span className="text-gray-400 text-sm">to</span>
              <input type="number" value={maxDuration} onChange={(e) => setMaxDuration(parseInt(e.target.value) || 0)} min="10" max="600" disabled={loading || disabled} className="w-20 bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 focus:outline-none focus:border-teal-500 disabled:opacity-50" />
              <span className="text-sm text-gray-400">seconds</span>
            </div>
            {renderModelPicker()}
            {renderCustomInstructions()}
          </div>
        )}

        {/* Story Mode */}
        {mode === "story" && (
          <div className="space-y-2">
            <div className="border border-purple-100 bg-purple-50 rounded-lg p-3">
              <p className="text-sm text-purple-700">Story mode: AI will identify narrative arcs across the video and produce longer reels (60-180s) by selecting contiguous sections or merging non-contiguous segments with crossfade transitions.</p>
            </div>
            <div className="flex items-center gap-3">
              <span className="text-sm text-gray-500">Story duration:</span>
              <input type="number" value={storyMinDuration} onChange={(e) => setStoryMinDuration(parseInt(e.target.value) || 0)} min="30" max="300" disabled={loading || disabled} className="w-20 bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 focus:outline-none focus:border-purple-500 disabled:opacity-50" />
              <span className="text-gray-400 text-sm">to</span>
              <input type="number" value={storyMaxDuration} onChange={(e) => setStoryMaxDuration(parseInt(e.target.value) || 0)} min="60" max="600" disabled={loading || disabled} className="w-20 bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 focus:outline-none focus:border-purple-500 disabled:opacity-50" />
              <span className="text-sm text-gray-400">seconds</span>
            </div>
            <button type="button" onClick={() => setShowPromptEditor(!showPromptEditor)} className="text-sm text-purple-600 hover:text-purple-700">
              {showPromptEditor ? "Hide" : "Edit"} AI prompt
            </button>
            {showPromptEditor && (
              <div className="space-y-2 border border-gray-200 rounded-lg p-3">
                {promptVersions.length > 0 && (
                  <div className="flex items-center gap-2">
                    <span className="text-sm text-gray-500">Load version:</span>
                    <select onChange={handleLoadVersion} defaultValue="" className="text-sm bg-white border border-gray-300 rounded px-2 py-1 text-gray-700 focus:outline-none focus:border-purple-500">
                      <option value="" disabled>Select version...</option>
                      {promptVersions.map((pv) => <option key={pv.version} value={pv.version}>v{pv.version} ({new Date(pv.created_at).toLocaleDateString()})</option>)}
                    </select>
                  </div>
                )}
                <textarea value={systemPrompt} onChange={(e) => setSystemPrompt(e.target.value)} rows={10} disabled={loading || disabled} className="w-full text-sm font-mono bg-white border border-gray-300 rounded-lg px-3 py-2 text-gray-900 placeholder-gray-400 focus:outline-none focus:border-purple-500 disabled:opacity-50 resize-y" placeholder="System prompt for story analysis..." />
                <p className="text-xs text-gray-400">Use {"{min_duration}"} and {"{max_duration}"} as placeholders for story duration values.</p>
              </div>
            )}
            {renderModelPicker()}
            {renderCustomInstructions()}
          </div>
        )}

        {/* Platform selection with Universal toggle */}
        <div className="space-y-2">
          <div className="flex items-center gap-4">
            <span className="text-sm text-gray-500">Export for:</span>
            <label className={`flex items-center gap-1.5 text-sm cursor-pointer ${disabled || loading ? "opacity-50 pointer-events-none" : ""}`}>
              <input type="checkbox" checked={useUniversalExport} onChange={toggleUniversalExport} disabled={loading || disabled} className="rounded border-gray-300 text-green-600 focus:ring-green-500" />
              <span className="font-medium">Universal</span>
              <span className="text-xs text-gray-400">(works on all platforms)</span>
            </label>
          </div>
          {!useUniversalExport && (
            <div className="flex items-center gap-4 ml-16">
              {ALL_PLATFORMS.map(({ key, label }) => (
                <label key={key} className={`flex items-center gap-1.5 text-sm cursor-pointer ${disabled || loading ? "opacity-50 pointer-events-none" : ""}`}>
                  <input type="checkbox" checked={platforms.includes(key)} onChange={() => togglePlatform(key)} disabled={loading || disabled} className="rounded border-gray-300 text-blue-600 focus:ring-blue-500" />
                  {label}
                </label>
              ))}
            </div>
          )}
        </div>

        {/* Captions */}
        <div className="space-y-2">
          <div className="flex items-center gap-3">
            <span className="text-sm text-gray-500">Captions:</span>
            <button type="button" onClick={() => setCaptionMode("default")} className={`text-sm px-3 py-1 rounded-full transition-colors ${captionMode === "default" ? "bg-green-600 text-white" : "bg-gray-200 text-gray-600 hover:bg-gray-300"}`}>Default</button>
            <button type="button" onClick={() => setCaptionMode("custom")} className={`text-sm px-3 py-1 rounded-full transition-colors ${captionMode === "custom" ? "bg-blue-600 text-white" : "bg-gray-200 text-gray-600 hover:bg-gray-300"}`}>Custom style</button>
            <button type="button" onClick={() => setCaptionMode("none")} className={`text-sm px-3 py-1 rounded-full transition-colors ${captionMode === "none" ? "bg-gray-600 text-white" : "bg-gray-200 text-gray-600 hover:bg-gray-300"}`}>No captions</button>
          </div>
          {captionMode !== "none" && captionLanguages.length > 0 && (
            <div className="flex items-center gap-3">
              <span className="text-sm text-gray-500">Caption language:</span>
              {captionLanguages.map((lang) => (
                <button
                  key={lang.id}
                  type="button"
                  onClick={() => setCaptionLanguage(lang.id)}
                  disabled={loading || disabled}
                  className={`text-sm px-3 py-1 rounded-full transition-colors ${captionLanguage === lang.id ? "bg-green-600 text-white" : "bg-gray-200 text-gray-600 hover:bg-gray-300"}`}
                >
                  {lang.label}
                </button>
              ))}
            </div>
          )}
          {captionMode === "custom" && <div className="mt-2"><CaptionStyleEditor style={captionStyle} onChange={setCaptionStyle} disabled={loading || disabled} /></div>}
        </div>

        {/* Transcription */}
        <div className="flex items-center gap-3">
          <span className="text-sm text-gray-500">Transcription:</span>
          <label className={`flex items-center gap-1.5 text-sm cursor-pointer ${disabled || loading ? "opacity-50 pointer-events-none" : ""}`}>
            <input type="checkbox" checked={forceTranscribe} onChange={(e) => setForceTranscribe(e.target.checked)} disabled={loading || disabled} className="rounded border-gray-300 text-blue-600 focus:ring-blue-500" />
            <span>Transcribe from scratch</span>
            <span className="text-xs text-gray-400">(ignore and replace any transcript already stored for this video)</span>
          </label>
        </div>

        {/* Background Music */}
        {projectId && audioTracks.length > 0 && (
          <div className="border border-gray-200 rounded-lg p-3 space-y-2">
            <p className="text-sm font-medium text-gray-700">Background Music</p>
            <select value={audioTrackId} onChange={(e) => setAudioTrackId(e.target.value)} disabled={loading || disabled} className="flex-1 text-sm bg-white border border-gray-300 rounded px-2 py-1 text-gray-700 focus:outline-none focus:border-blue-500 disabled:opacity-50">
              <option value="">None</option>
              {audioTracks.map((t) => <option key={t.id} value={t.id}>{t.original_name}</option>)}
            </select>
            {audioTrackId && (
              <div className="flex items-center gap-4">
                <label className="flex items-center gap-1.5 text-xs text-gray-500">Volume<input type="range" min="0" max="100" value={audioVolume} onChange={(e) => setAudioVolume(parseInt(e.target.value))} disabled={loading || disabled} className="w-24" /><span className="w-8 text-right">{audioVolume}%</span></label>
                <label className="flex items-center gap-1 text-xs text-gray-500">Fade in<input type="number" value={audioFadeIn} onChange={(e) => setAudioFadeIn(parseFloat(e.target.value) || 0)} min="0" max="10" step="0.5" disabled={loading || disabled} className="w-14 text-xs bg-white border border-gray-300 rounded px-1 py-0.5 text-gray-700 focus:outline-none focus:border-blue-500 disabled:opacity-50" />s</label>
                <label className="flex items-center gap-1 text-xs text-gray-500">Fade out<input type="number" value={audioFadeOut} onChange={(e) => setAudioFadeOut(parseFloat(e.target.value) || 0)} min="0" max="10" step="0.5" disabled={loading || disabled} className="w-14 text-xs bg-white border border-gray-300 rounded px-1 py-0.5 text-gray-700 focus:outline-none focus:border-blue-500 disabled:opacity-50" />s</label>
              </div>
            )}
          </div>
        )}

        {/* Overlays */}
        {projectId && overlaysList.length > 0 && (
          <div className="border border-gray-200 rounded-lg p-3 space-y-2">
            <p className="text-sm font-medium text-gray-700">Intro / Outro Overlays</p>
            <div className="flex flex-wrap gap-3">
              <div className="flex items-center gap-2">
                <span className="text-xs text-gray-500">Intro:</span>
                <select value={introOverlayId} onChange={(e) => setIntroOverlayId(e.target.value)} disabled={loading || disabled} className="text-sm bg-white border border-gray-300 rounded px-2 py-1 text-gray-700 focus:outline-none focus:border-blue-500 disabled:opacity-50">
                  <option value="">None</option>
                  {overlaysList.filter((o) => o.overlay_type === "intro").map((o) => <option key={o.id} value={o.id}>{o.original_name}</option>)}
                </select>
                {introOverlayId && <label className="flex items-center gap-1 text-xs text-gray-500"><input type="number" value={introDuration} onChange={(e) => setIntroDuration(parseFloat(e.target.value) || 2)} min="0.5" max="10" step="0.5" disabled={loading || disabled} className="w-14 text-xs bg-white border border-gray-300 rounded px-1 py-0.5 text-gray-700 focus:outline-none focus:border-blue-500 disabled:opacity-50" />sec</label>}
              </div>
              <div className="flex items-center gap-2">
                <span className="text-xs text-gray-500">Outro:</span>
                <select value={outroOverlayId} onChange={(e) => setOutroOverlayId(e.target.value)} disabled={loading || disabled} className="text-sm bg-white border border-gray-300 rounded px-2 py-1 text-gray-700 focus:outline-none focus:border-blue-500 disabled:opacity-50">
                  <option value="">None</option>
                  {overlaysList.filter((o) => o.overlay_type === "outro").map((o) => <option key={o.id} value={o.id}>{o.original_name}</option>)}
                </select>
                {outroOverlayId && <label className="flex items-center gap-1 text-xs text-gray-500"><input type="number" value={outroDuration} onChange={(e) => setOutroDuration(parseFloat(e.target.value) || 3)} min="0.5" max="10" step="0.5" disabled={loading || disabled} className="w-14 text-xs bg-white border border-gray-300 rounded px-1 py-0.5 text-gray-700 focus:outline-none focus:border-blue-500 disabled:opacity-50" />sec</label>}
              </div>
            </div>
          </div>
        )}

        {/* Save as Template */}
        {projectId && (
          <div className="flex items-center gap-2">
            <button type="button" onClick={handleSaveTemplate} disabled={savingTemplate || loading || disabled} className="text-sm text-gray-500 hover:text-blue-600 disabled:opacity-50">
              {savingTemplate ? "Saving..." : "Save as template"}
            </button>
            {templateSaved && <span className="text-sm text-green-600">Template saved</span>}
          </div>
        )}
      </form>
    </div>
  );
}

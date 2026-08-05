// The steps the progress bar draws, and how a reported step maps onto them.
//
// The pipeline reports finer-grained steps than the bar has beads for:
// "merging", "mixing", "overlays", "preview", "export_start" and
// "caption_skipped" all happen, and none of them is a bead. Looking a reported
// step up directly returns -1 for those, which draws every bead as neither
// reached nor current - the whole bar greys out mid-render and then comes back,
// reading as a job that went backwards.
//
// Each of those sub-steps happens *after* some bead, so the honest answer is
// the last bead the job actually reached rather than nothing at all.

export const STEPS = [
  { key: "download", label: "Download" },
  { key: "transcribe", label: "Transcribe" },
  { key: "analyze", label: "Analyze" },
  { key: "extract", label: "Extract" },
  { key: "crop", label: "Crop" },
  { key: "caption", label: "Caption" },
  { key: "export", label: "Export" },
];

/**
 * Which bead to light for a reported step.
 *
 * @param currentStep the step the pipeline just reported
 * @param lastIndex the index this returned last time, carried by the caller
 * @returns the bead index, or -1 before any recognised step has arrived
 */
export function resolveStepIndex(currentStep, lastIndex = -1) {
  const found = STEPS.findIndex((s) => s.key === currentStep);
  return found === -1 ? lastIndex : found;
}

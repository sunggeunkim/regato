// Job statuses are stored as snake_case identifiers. Anywhere one is shown to a
// person it goes through here, so a multi-word status never leaks underscores
// into the UI.
const STATUS_LABELS = {
  waiting_for_gpu: "waiting for GPU",
};

export function statusLabel(status) {
  if (!status) return "";
  return STATUS_LABELS[status] || status;
}

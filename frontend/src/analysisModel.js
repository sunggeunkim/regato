/** The modes whose jobs reach the analyze stage.
 *
 * Mirrors `analysis_model.ANALYSING_MODES` on the server. A job in any other
 * mode - hand-cut segments, a clip merge - never asks a model anything, so it
 * has no analysis model to show and none to change.
 */
export const ANALYSING_MODES = ["ai", "scene", "story"];

export function analyses(mode) {
  return ANALYSING_MODES.includes(mode);
}

/**
 * Which analysis model a picker should start on.
 *
 * Kept out of the components because two of them need the same answer and it
 * has more cases than it looks: a job made before the choice existed recorded
 * nothing, a manual or merge job records nothing on purpose, and a job can
 * name a model that has since been withdrawn from the catalogue.
 *
 * A picker seeded with a model the catalogue does not hold is worse than one
 * seeded with nothing. The `<select>` shows its first option regardless, so
 * what the box displays and what the form holds come apart, and submitting
 * sends a model the server will refuse - which, for a withdrawn model, is the
 * very refusal that sent the user to the picker in the first place.
 *
 * @param recorded  what the job recorded, if anything
 * @param models    the catalogue, as served
 * @param fallback  the catalogue's own default
 * @returns a model id the catalogue holds, or "" when it holds nothing yet
 */
export function pickerStartsOn(recorded, models, fallback) {
  const offered = (models || []).map((m) => m.id);
  if (!offered.length) return "";
  if (offered.includes(recorded)) return recorded;
  if (offered.includes(fallback)) return fallback;
  return offered[0];
}

import { $, escapeHtml } from "../utils.js";

const RESULT_TITLES = {
  success: "Mission réussie",
  failure: "Mission échouée",
  clarification_needed: "Précision demandée",
};

// Affiche un MissionResult.
export function setResult(result) {
  if (!result || !Object.hasOwn(RESULT_TITLES, result.status)) {
    resetResult();
    return;
  }
  const box = $("#mission-result");
  let title = RESULT_TITLES[result.status];
  if (Number.isSafeInteger(result.attempts) && result.attempts > 0) {
    title += ` · ${result.attempts} tentative${result.attempts > 1 ? "s" : ""}`;
  }

  let html = `<strong>${title}</strong>${escapeHtml(result.explanation)}`;
  if (result.last_error) {
    html += `<br><small>Dernière erreur : ${escapeHtml(result.last_error)}</small>`;
  }
  if (result.clarification_question) {
    html += `<br><em>${escapeHtml(result.clarification_question)}</em>`;
  }

  box.hidden = false;
  box.dataset.status = result.status;
  box.innerHTML = html;
}

export function resetResult() {
  $("#mission-result").hidden = true;
}

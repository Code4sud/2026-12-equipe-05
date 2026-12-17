import { $, escapeHtml } from "../utils.js";

const RESULT_TITLES = {
  success: "Mission réussie",
  failure: "Mission échouée",
  clarification_needed: "Précision demandée",
};

// Un clic sur le bandeau le masque jusqu'au résultat suivant : le backend ne
// renvoie le résultat que s'il change, il ne réapparaît donc pas tout seul.
let masquageBranche = false;
function brancherMasquage(box) {
  if (masquageBranche) return;
  masquageBranche = true;
  box.addEventListener("click", resetResult);
}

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

  let html = `<button class="result-close" type="button" aria-label="Masquer le résultat">×</button>`
    + `<strong>${title}</strong>${escapeHtml(result.explanation)}`;
  if (result.last_error) {
    html += `<br><small>Dernière erreur : ${escapeHtml(result.last_error)}</small>`;
  }
  if (result.clarification_question) {
    html += `<br><em>${escapeHtml(result.clarification_question)}</em>`;
  }

  brancherMasquage(box);
  box.title = "Cliquer pour masquer";
  box.hidden = false;
  box.dataset.status = result.status;
  box.innerHTML = html;
}

export function resetResult() {
  $("#mission-result").hidden = true;
}

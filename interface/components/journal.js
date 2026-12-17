import { findObject, findPlatform } from "../state.js";
import {
  $, currentTime, escapeHtml, scrollToBottom, describeObject, describePlatform, actionLabel, STEP_FR,
} from "../utils.js";

/* =========================================================================
   Journal : décision, commande, résultat, vérification, observation.
   Tout le texte affiché est construit ici à partir des champs de
   l'événement (identifiants, nombres, codes) : aucun texte libre venu
   de l'extérieur n'est inséré tel quel, et tout est échappé.
   ========================================================================= */

// Motifs d'une décision (champ `reason` d'un événement "plan").
const REASON_FR = {
  instruction: "destination indiquée dans la consigne",
  clarification: "cube choisi après précision de l’utilisateur",
  same_color: "plateau de la même couleur",
  retry_higher_approach: "nouvelle tentative, approche plus haute",
};

// Contrôles d'une vérification (champ `check`).
const CHECK_FR = {
  object_on_platform: "objet sur le plateau",
  cubes_sorted: "cubes rangés",
  mission_result: "résultat de la mission",
};

const OBSERVATION_FR = {
  observe_scene: "Observation de la scène",
  detect_objects: "Détection des objets",
  appel_llm: "Compréhension de la consigne",
  unknown: "Appel d’un outil non répertorié",
};

// Compteurs du journal, affichés en tête du panneau.
const journal = { commands: 0, failures: 0, pendingCommands: [] };

// "0.21", "60", "-57"
function formatNumber(value) {
  return String(Number(value.toFixed(3)));
}

// Valeur lisible : identifiant de la scène décrit, nombre arrondi, sinon texte brut.
function describeValue(value) {
  if (value === null || value === undefined) return "rien";
  if (typeof value === "number") return formatNumber(value);
  if (typeof value === "boolean") return value ? "oui" : "non";
  if (typeof value === "object") {
    return Object.entries(value).map(([key, item]) => `${key}=${describeValue(item)}`).join(", ");
  }
  if (findObject(value)) return describeObject(value);
  if (findPlatform(value)) return describePlatform(value);
  return String(value);
}

// "move_pose(x=0.21, y=0.08, z=0.12)"
function formatCall(tool, args = {}) {
  const list = Object.entries(args).map(([key, value]) => `${key}=${describeValue(value)}`);
  return `${tool}(${list.join(", ")})`;
}

// Code connu traduit, sinon le code lui-même.
function codeLabel(labels, code) {
  return labels[code] || code;
}

function actionNumber(event) {
  return Number.isInteger(event.action) ? ` · action ${event.action + 1}` : "";
}

// Une ligne du journal : icône, type, heure, puis le contenu.
function logEntry(type, kind, body, status) {
  const time = currentTime();
  const item = document.createElement("li");
  item.title = time;
  item.className = "log-entry";
  item.dataset.type = type;
  if (status) item.dataset.status = status;
  item.innerHTML = `
    <span class="log-icon" aria-hidden="true"></span>
    <span class="log-kind">${escapeHtml(kind)}</span>
    <span class="log-time">${time}</span>
    <span class="log-body">${body}</span>`;

  const log = $("#event-log");
  log.append(item);
  scrollToBottom(log);
  return item;
}

// { type: "plan", action, object_id, destination_id, reason, attempt }
function logPlan(event) {
  let body = escapeHtml(actionLabel(event.object_id, event.destination_id));
  const notes = [];
  if (event.reason) notes.push(codeLabel(REASON_FR, event.reason));
  if (event.attempt > 1) notes.push(`tentative ${event.attempt}`);
  if (notes.length) body += `<small>${escapeHtml(notes.join(" · "))}</small>`;

  logEntry("plan", `Décision${actionNumber(event)}`, body);
}

// { type: "command", id, action, step, tool, args }
function logCommand(event) {
  // Une ligne par commande : l'étape tient lieu de type, l'heure passe en infobulle.
  const step = event.step ? codeLabel(STEP_FR, event.step) : "commande";
  const body = `<code>${escapeHtml(formatCall(event.tool, event.args))}</code>`;
  const item = logEntry("command", step, body, "pending");
  journal.pendingCommands.push({ id: event.id, item });
  journal.commands += 1;
  renderJournalMeta();
}

// Commande visée par un résultat : même id, sinon la dernière en attente.
function takePendingCommand(commandId) {
  const pending = journal.pendingCommands;
  const index = commandId === undefined
    ? pending.length - 1
    : pending.findIndex((command) => command.id === commandId);
  if (index < 0) return null;
  return pending.splice(index, 1)[0].item;
}

// { type: "command_result", command_id, success, error_message }
function logCommandResult(event) {
  const ok = event.success === true;
  const item = takePendingCommand(event.command_id)
    || logEntry("command_result", "Résultat", "");

  item.dataset.status = ok ? "ok" : "error";
  const result = document.createElement("span");
  result.className = "log-result";
  result.textContent = ok ? "réussi" : `échec : ${event.error_message || "sans message"}`;
  item.querySelector(".log-body").append(result);

  if (!ok) journal.failures += 1;
  renderJournalMeta();
}

// { type: "verification", action, object_id, check, expected, observed, ok }
function logVerification(event) {
  const subject = event.object_id
    ? describeObject(event.object_id)
    : codeLabel(CHECK_FR, event.check || "contrôle");
  const verdict = event.ok ? "ok" : "ko";
  let body = escapeHtml(subject);
  if (event.expected !== undefined || event.observed !== undefined) {
    body += `
    <span class="log-compare">
      attendu <b>${escapeHtml(describeValue(event.expected))}</b>
      · observé <b>${escapeHtml(describeValue(event.observed))}</b>
    </span>`;
  }
  body += `<span class="log-result">${verdict}</span>`;
  if (event.error_message) body += `<small>${escapeHtml(event.error_message)}</small>`;

  logEntry("verification", `Vérification${actionNumber(event)}`, body, event.ok ? "ok" : "error");
}

function logObservation(event) {
  const label = Object.hasOwn(OBSERVATION_FR, event.tool) ? OBSERVATION_FR[event.tool] : OBSERVATION_FR.unknown;
  if (event.tool === "appel_llm") {
    const fournisseur = { oreus: "Oreus", gemini: "Gemini" }[event.fournisseur] ?? event.fournisseur;
    const details = [label, fournisseur, event.error || "JSON validé", `${event.duree_ms} ms`];
    if (Number.isInteger(event.tokens)) details.push(`${event.tokens} jetons`);
    logEntry("observation", "Modèle", escapeHtml(details.join(" · ")));
    return;
  }
  logEntry("observation", "Outil", escapeHtml(label));
}

const EVENT_RENDERERS = {
  plan: logPlan,
  command: logCommand,
  command_result: logCommandResult,
  verification: logVerification,
  observation: logObservation,
};

// Point d'entrée du journal : un événement structuré (voir interface/README.md).
export function logEvent(event) {
  const render = EVENT_RENDERERS[event?.type];
  if (!render) {
    console.warn("Événement de journal ignoré :", event);
    return;
  }
  render(event);
}

function renderJournalMeta() {
  const failures = journal.failures ? ` · ${journal.failures} échec(s)` : "";
  $("#log-meta").textContent = journal.commands
    ? `${journal.commands} commande(s)${failures}`
    : "";
}

export function resetJournal() {
  journal.pendingCommands = [];
  journal.commands = 0;
  journal.failures = 0;
  $("#event-log").innerHTML = "";
  renderJournalMeta();
}

export function setJournalMission(base, missionId) {
  const lien = $("#log-download");
  lien.hidden = !missionId;
  if (missionId) lien.href = `${base}/ui/log/${encodeURIComponent(missionId)}`;
  else lien.removeAttribute("href");
}

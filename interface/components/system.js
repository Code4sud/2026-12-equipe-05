import { $, escapeHtml } from "../utils.js";

// Pastilles de l'état du système (barre du haut) : pour chaque valeur,
// un libellé et un ton (ok, info, warn, error, ou null pour neutre).
const SYSTEM_BADGES = {
  agent: {
    title: "Agent",
    states: {
      idle: { label: "En attente", tone: null },
      thinking: { label: "Réflexion", tone: "info" },
      executing: { label: "Exécution", tone: "ok" },
      verifying: { label: "Vérification", tone: "info" },
      waiting_user: { label: "Question", tone: "warn" },
      done: { label: "Terminé", tone: "ok" },
      error: { label: "Erreur", tone: "error" },
    },
  },
  robot: {
    title: "Robot",
    states: {
      idle: { label: "Immobile", tone: null },
      moving: { label: "En mouvement", tone: "info" },
      stopped: { label: "Arrêté", tone: "warn" },
      error: { label: "Erreur", tone: "error" },
      unknown: { label: "Inconnu", tone: null },
    },
  },
  vision: {
    title: "Vision",
    states: {
      ready: { label: "Prête", tone: "ok" },
      busy: { label: "Analyse", tone: "info" },
      unknown: { label: "Inconnue", tone: null },
    },
  },
  // Connexion à l'API REST de la sandbox (suivie par cameras.js).
  sandbox: {
    title: "Sandbox",
    states: {
      ok: { label: "Connectée", tone: "ok" },
      error: { label: "Injoignable", tone: "error" },
      unknown: { label: "Inconnue", tone: null },
    },
  },
  backend: {
    title: "Backend",
    states: {
      ok: { label: "Connecté", tone: "ok" },
      error: { label: "Injoignable", tone: "error" },
      unknown: { label: "Inconnu", tone: null },
      off: { label: "Non branché", tone: null },
    },
  },
};

const system = { agent: "idle", robot: "unknown", vision: "unknown", sandbox: "unknown", backend: "off" };

function statusPill(key) {
  const badge = SYSTEM_BADGES[key];
  const value = system[key];
  const { label, tone } = badge.states[value] || { label: value, tone: null };
  const toneAttribute = tone ? ` data-tone="${tone}"` : "";

  return `
    <li class="pill"${toneAttribute}>
      <i></i><span class="pill-title">${badge.title}</span>${escapeHtml(label)}
    </li>`;
}

function renderSystem() {
  $("#system-status").innerHTML = Object.keys(SYSTEM_BADGES).map(statusPill).join("");
}

// changes : { agent, robot, vision, sandbox, backend } (clés de SYSTEM_BADGES)
export function setSystem(changes) {
  Object.assign(system, changes);
  renderSystem();
}

// id : sandbox | backend ; status : ok | error | unknown | off
export function setConnection(id, status) {
  setSystem({ [id]: status });
}

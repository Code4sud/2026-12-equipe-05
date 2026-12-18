import { $, escapeHtml } from "./utils.js";
import { seedValide } from "./backend.js";
// Scénarios du challenge (annexe A) : menu et consigne pré-remplie.
const SCENARIOS = [
  { id: "S1", label: "S1 — Pick & place simple", prompt: "Dépose le cube bleu sur le plateau bleu." },
  { id: "S2", label: "S2 — Taille + destination", prompt: "Dépose le grand cube jaune sur le plateau de droite." },
  { id: "S3", label: "S3 — Tri multi-objets", prompt: "Range tous les cubes sur les plateaux de même couleur." },
  { id: "S4", label: "S4 — Règle de taille", prompt: "Mets les grands cubes sur le plateau rouge et les petits sur le bleu." },
  { id: "S5", label: "S5 — Proximité", prompt: "Prends le cube bleu situé le plus près du cube jaune." },
  { id: "S6", label: "S6 — Ordre et comptage", prompt: "Prends le troisième cube bleu à gauche du dernier jaune." },
  {
    id: "S7",
    label: "S7 — Règle avec exception",
    prompt: "Range les petits cubes par couleur, sauf le bleu le plus à droite qui va sur le plateau jaune.",
  },
  { id: "S8", label: "S8 — Objectif global", prompt: "Range la scène selon les règles annoncées, puis vérifie le résultat." },
  {
    id: "S9",
    label: "S9 — Ambiguïté",
    prompt: "Exécute le rangement ; si la consigne est ambiguë, demande une précision avant d'agir.",
  },
];

const scenarioSelect = $("#scenario-select");
const chatInput = $("#chat-text");
const seedInput = $("#scenario-seed");
const chargerButton = $("#scenario-load");
const rechargerButton = $("#scenario-reload");
const boutonEnvoyer = $('#chat-form button[type="submit"]');

let missionEnCours = false;
let questionBackend = false;
let clarificationEnCours = false;
let backendConfigure = false;
let chargementScenario = false;
let chargementBackend = false;
// { scenario, seed } chargés côté backend, ou null tant qu'aucun scénario ne l'est.
let scenarioBackend = null;
let scenarioChoisi = false;

// Robot occupé : mission en cours ou scénario en chargement (ici ou ailleurs).
// Seul l'arrêt d'urgence reste disponible. Le backend refuse de toute façon ces
// ordres (409) ; la page évite simplement de les envoyer.
export function robotOccupe() {
  return missionEnCours || chargementScenario || chargementBackend;
}

function actualiserCommandes() {
  const occupe = robotOccupe();
  scenarioSelect.disabled = occupe || clarificationEnCours || questionBackend;
  seedInput.disabled = occupe || !scenarioSelect.value;
  chargerButton.disabled = !backendConfigure || occupe || clarificationEnCours
    || questionBackend || !scenarioSelect.value;
  // Recharger reste possible pendant une demande de précision : il l'annule.
  rechargerButton.disabled = !backendConfigure || occupe || !scenarioBackend;
  rechargerButton.title = scenarioBackend
    ? `Recharger ${scenarioBackend.scenario} avec la seed ${scenarioBackend.seed} : scène et bras remis à zéro`
    : "Aucun scénario chargé";
  // aria-disabled et non disabled : le chat gère lui-même disabled pendant
  // l'envoi d'une réponse. La saisie reste possible, seul l'envoi est bloqué.
  boutonEnvoyer.setAttribute("aria-disabled", String(occupe));
  boutonEnvoyer.title = chargementScenario || chargementBackend
    ? "Chargement du scénario en cours"
    : occupe ? "Mission en cours : attendre la fin ou appuyer sur Arrêt" : "";
}

export function setActiviteBackend(mission, question, chargement = false, scenario = null) {
  missionEnCours = mission;
  questionBackend = question;
  chargementBackend = chargement;
  scenarioBackend = scenario;
  actualiserCommandes();
}

export function setClarificationEnCours(enCours) {
  clarificationEnCours = enCours;
  actualiserCommandes();
}

function findScenario(id) {
  return SCENARIOS.find((scenario) => scenario.id === id);
}

export function setMission(id) {
  const scenario = findScenario(id);
  $("#mission-title").textContent = scenario ? `Mission ${scenario.label}` : "Mission libre";
  $("#scenario-select").value = id;
  actualiserCommandes();
}

export function initialiserScenario(id) {
  if (!scenarioChoisi) setMission(id);
}

export function initScenarios(ui, backend) {
  ui.setJoints([]);
  const scenarioOptions = SCENARIOS.map(
    (scenario) => `<option value="${scenario.id}">${escapeHtml(scenario.label)}</option>`
  );
  scenarioSelect.innerHTML = `<option value="">Mission libre</option>${scenarioOptions.join("")}`;
  backendConfigure = Boolean(backend.base);
  const seed = new URLSearchParams(location.search).get("seed");
  if (seed && /^\d+$/.test(seed) && seedValide(Number(seed))) seedInput.value = String(Number(seed));
  actualiserCommandes();

  // Choisir un scénario pré-remplit la consigne correspondante.
  scenarioSelect.addEventListener("change", () => {
    scenarioChoisi = true;
    setMission(scenarioSelect.value);
    const scenario = findScenario(scenarioSelect.value);
    chatInput.value = scenario ? scenario.prompt : "";
    chatInput.focus();
  });

  async function charger(id, seed) {
    chargementScenario = true;
    actualiserCommandes();
    try {
      const resultat = await backend.chargerScenario(id, seed);
      if (resultat) seedInput.value = String(resultat.seed);
      return resultat;
    } finally {
      chargementScenario = false;
      actualiserCommandes();
    }
  }

  chargerButton.addEventListener("click", () => {
    const seed = seedInput.value === "" ? undefined : seedInput.valueAsNumber;
    if (!seedInput.validity.valid || (seed !== undefined && !seedValide(seed))) {
      ui.addMessage("system", "La seed doit être un entier positif ou nul.", "error");
      seedInput.focus();
      return;
    }
    charger(scenarioSelect.value, seed);
  });

  // Même scénario, même seed, sans repasser par le menu.
  rechargerButton.addEventListener("click", async () => {
    if (!scenarioBackend) return;
    const { scenario, seed } = scenarioBackend;
    if (await charger(scenario, seed)) {
      scenarioChoisi = true;
      setMission(scenario);
    }
  });
}

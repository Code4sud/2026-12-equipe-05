import { $, escapeHtml } from "./utils.js";
import { seedValide } from "./backend.js";
import "./mock.js";

const { MOCK } = window;

const scenarioSelect = $("#scenario-select");
const chatInput = $("#chat-text");
const demoButton = $("#demo-btn");
const seedInput = $("#scenario-seed");
const chargerButton = $("#scenario-load");

let missionEnCours = false;
let questionBackend = false;
let clarificationEnCours = false;
let backendConfigure = false;
let chargementScenario = false;
let scenarioChoisi = false;

function actualiserCommandes() {
  scenarioSelect.disabled = clarificationEnCours || questionBackend;
  demoButton.disabled = missionEnCours || scenarioSelect.disabled;
  seedInput.disabled = !scenarioSelect.value;
  chargerButton.disabled = !backendConfigure || missionEnCours || clarificationEnCours
    || questionBackend || seedInput.disabled || chargementScenario;
}

export function setActiviteBackend(mission, question) {
  missionEnCours = mission;
  questionBackend = question;
  actualiserCommandes();
}

export function setClarificationEnCours(enCours) {
  clarificationEnCours = enCours;
  actualiserCommandes();
}

function findScenario(id) {
  return MOCK.SCENARIOS.find((scenario) => scenario.id === id);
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

// Démo factice : chaque étape de MOCK.DEMO est programmée avec setTimeout.
let demoTimers = [];

export function stopDemo() {
  demoTimers.forEach(clearTimeout);
  demoTimers = [];
}

function playDemo(steps) {
  stopDemo();
  demoTimers = steps.map(([delayMs, run]) => setTimeout(run, delayMs));
}

export function initDemo(ui, backend) {
  ui.setJoints(MOCK.JOINTS, MOCK.HOME_Z);
  const scenarioOptions = MOCK.SCENARIOS.map(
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
    if (demoTimers.length) {
      stopDemo();
      ui.reset();
      ui.setSystem({ robot: "idle" });
      ui.setJoints(MOCK.JOINTS, MOCK.HOME_Z);
    }
    setMission(scenarioSelect.value);
    const scenario = findScenario(scenarioSelect.value);
    chatInput.value = scenario ? scenario.prompt : "";
    chatInput.focus();
  });

  demoButton.addEventListener("click", () => {
    scenarioChoisi = true;
    if (backend.base) backend.afficherDemo();
    chatInput.value = "";
    playDemo(MOCK.DEMO(ui, scenarioSelect.value, playDemo));
  });

  chargerButton.addEventListener("click", async () => {
    const seed = seedInput.value === "" ? undefined : seedInput.valueAsNumber;
    if (!seedInput.validity.valid || (seed !== undefined && !seedValide(seed))) {
      ui.addMessage("system", "La seed doit être un entier positif ou nul.", "error");
      seedInput.focus();
      return;
    }
    chargementScenario = true;
    actualiserCommandes();
    try {
      const resultat = await backend.chargerScenario(scenarioSelect.value, seed);
      if (resultat) seedInput.value = String(resultat.seed);
    } finally {
      chargementScenario = false;
      actualiserCommandes();
    }
  });
}

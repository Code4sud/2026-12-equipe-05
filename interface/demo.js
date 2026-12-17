import { $, escapeHtml } from "./utils.js";
import "./mock.js";

const { MOCK } = window;

const scenarioSelect = $("#scenario-select");
const chatInput = $("#chat-text");
const demoButton = $("#demo-btn");

let missionEnCours = false;
let questionBackend = false;
let clarificationEnCours = false;

function actualiserCommandes() {
  scenarioSelect.disabled = clarificationEnCours || questionBackend;
  demoButton.disabled = missionEnCours || scenarioSelect.disabled;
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

  // Choisir un scénario pré-remplit la consigne correspondante.
  scenarioSelect.addEventListener("change", () => {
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
    if (backend.base) backend.afficherDemo();
    chatInput.value = "";
    playDemo(MOCK.DEMO(ui, scenarioSelect.value, playDemo));
  });
}

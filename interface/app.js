import { setDepth } from "./components/depth.js";
import { $ } from "./utils.js";
import { creerBackend, lireBaseAgent } from "./backend.js";
import { initDemo, initialiserScenario, setMission, stopDemo, setActiviteBackend } from "./demo.js";
import {
  addMessage, awaitClarification, resolveClarification, resetChat, setInstructionHandler,
} from "./components/chat.js";
import { logEvent, resetJournal, setJournalMission } from "./components/journal.js";
import { setJoints } from "./components/joints.js";
import { setPhase, setPlan, setActiveAction, completeAction, failAction, resetPlan } from "./components/plan.js";
import { setResult, resetResult } from "./components/result.js";
import {
  setScene, highlight, setSimulation, moveHighlight, setCamera, resetScene, stopSimulation,
} from "./components/scene.js";
import { setSystem, setConnection } from "./components/system.js";

function resetPanels() {
  resetScene();
  resetPlan();
  resetJournal();
  resetResult();
}

function resetMission() {
  stopDemo();
  resolveClarification();
  resetPanels();
}

function reset() {
  resetChat();
  resetPanels();
  setSystem({ agent: "idle", vision: "unknown" });
}

/* =========================================================================
   API publique
   ========================================================================= */

const ui = {
  addMessage,
  awaitClarification(question, onAnswer, options, statut) {
    stopDemo();
    awaitClarification(question, onAnswer, options, statut);
  },
  resolveClarification,
  logEvent,
  setJournalMission,
  setPhase,
  setScene,
  highlight,
  setSimulation,
  moveHighlight,
  setCamera,
  setDepth,
  setPlan,
  setActiveAction,
  completeAction,
  failAction,
  setSystem,
  setConnection,
  setJoints,
  setResult,
  setMission,
  initialiserScenario,
  setActiviteBackend,
  reset,
  resetMission,
};
window.AgentUI = ui;
const backend = creerBackend(lireBaseAgent(location.search, window.AGENT_API_URL), ui);
window.AgentBackend = backend;
if (backend.base) setInstructionHandler(backend.envoyerConsigne);

$("#estop-btn").addEventListener("click", () => {
  stopDemo();
  resolveClarification();
  stopSimulation();
  setSystem({ agent: "error", robot: "stopped" });
  const message = backend.base
    ? "Arrêt d'urgence déclenché. Confirmation du backend en attente."
    : "Arrêt d'urgence déclenché : toutes les commandes sont coupées.";
  addMessage("agent", message, "error");
  if (backend.base) backend.arreter();
});

reset();
initDemo(ui, backend);
addMessage("system", "Choisissez S1, S3 ou S9, puis « Rejouer une démo ». Par défaut, la démo joue S3.");
backend.start();

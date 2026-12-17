import { $, escapeHtml, actionLabel, STEP_FR } from "../utils.js";

const PHASES = [
  { key: "understand", label: "Compréhension" },
  { key: "perceive", label: "Perception" },
  { key: "plan", label: "Planification" },
  { key: "execute", label: "Exécution" },
  { key: "verify", label: "Vérification" },
];

// Ordre complet des phases, "done" compris, pour savoir où on en est.
const PHASE_ORDER = [...PHASES.map((phase) => phase.key), "done"];

const state = { phase: null, plan: null, progress: [] };

export function resetPlan() {
  state.phase = null;
  state.plan = null;
  state.progress = [];
  renderPlan();
}

// La phase en cours s'affiche dans le plan d'action (étapes et statut).
export function setPhase(phase) {
  state.phase = phase;
  renderPlan();
}

/* =========================================================================
   Plan d'action
   Étapes affichées : 3 étapes fixes (comprendre, observer, planifier),
   une étape par PlanAction, puis la vérification finale.
   ========================================================================= */

// pending / running / done pour une phase, d'après la phase en cours.
function phaseStatus(phaseKey) {
  const current = PHASE_ORDER.indexOf(state.phase);
  const target = PHASE_ORDER.indexOf(phaseKey);

  if (current < 0 || target > current) return "pending";
  if (target === current) return "running";
  return "done";
}

// Étape du plan correspondant à une PlanAction.
function actionStep(action, index) {
  const progress = state.progress[index] || { status: "pending" };

  const label = actionLabel(action.object_id, action.destination_id);

  // Sous-titre "saisie · 3/8" pendant l'exécution.
  let detail = null;
  if (progress.status === "running" && progress.step) {
    const stepName = STEP_FR[progress.step] || progress.step;
    const stepNumber = action.steps.indexOf(progress.step) + 1;
    detail = stepNumber ? `${stepName} · ${stepNumber}/${action.steps.length}` : stepName;
  }

  return { label, detail, status: progress.status };
}

function planStepItem(step) {
  const detail = step.detail
    ? `<span class="step-sub">${escapeHtml(step.detail)}</span>`
    : "";

  return `
    <li class="step" data-status="${step.status}">
      <span class="step-icon"></span>
      <span class="step-label">${escapeHtml(step.label)}${detail}</span>
    </li>`;
}

function renderPlan() {
  const steps = [
    { label: "Comprendre la consigne", status: phaseStatus("understand") },
    { label: "Observer la scène", status: phaseStatus("perceive") },
    { label: "Planifier les mouvements", status: phaseStatus("plan") },
  ];

  if (state.plan) {
    steps.push(...state.plan.actions.map(actionStep));
  } else {
    steps.push({ label: "Exécuter les actions", status: "pending" });
  }

  steps.push({ label: "Vérifier le résultat", status: phaseStatus("verify") });

  const list = $("#plan-steps");
  list.innerHTML = steps.map(planStepItem).join("");

  // Garde l'étape en cours au milieu de la liste quand elle défile.
  const running = list.querySelector('[data-status="running"]');
  if (running) {
    list.scrollTop = running.offsetTop - (list.clientHeight - running.offsetHeight) / 2;
  }

  const doneCount = steps.filter((step) => step.status === "done").length;
  const percent = Math.round((doneCount / steps.length) * 100);
  $("#plan-progress").style.width = `${percent}%`;
  $("#plan-progress-label").textContent = `${percent} %`;

  $("#plan-meta").textContent = planStatusText();
}

// Statut affiché en tête du plan : phase en cours, et nombre d'actions une fois planifié.
function planStatusText() {
  if (state.phase === "done") return "Terminé";

  const phase = PHASES.find((p) => p.key === state.phase);
  if (!phase) return "En attente";

  const actionCount = state.plan ? ` · ${state.plan.actions.length} action(s)` : "";
  return `${phase.label}${actionCount}`;
}

export function setPlan(plan) {
  state.plan = plan;
  state.progress = plan ? plan.actions.map(() => ({ status: "pending" })) : [];
  renderPlan();
}

export function setActiveAction(index, step) {
  state.progress[index] = { status: "running", step };
  renderPlan();
}

export function completeAction(index) {
  state.progress[index] = { status: "done" };
  renderPlan();
}

export function failAction(index) {
  state.progress[index] = { status: "failed" };
  renderPlan();
}

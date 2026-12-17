import { $, currentTime, escapeHtml, scrollToBottom } from "../utils.js";
import { robotOccupe, setClarificationEnCours } from "../scenarios.js";
import { previewChoice } from "./scene.js";
import { setResult, resetResult } from "./result.js";
import { setSystem } from "./system.js";

const chatInput = $("#chat-text");
const boutonEnvoyer = $('#chat-form button[type="submit"]');
const instructionPlaceholder = chatInput.placeholder;

let clarification = null;
let envoyerConsigne = () => {
  addMessage("system", "Backend agent non branché : consigne non envoyée.");
};

export function setInstructionHandler(handler) {
  envoyerConsigne = handler;
}

export function resetChat() {
  resolveClarification();
  $("#chat-log").innerHTML = "";
}

// kind : user | agent | system
// variant : progress | question | error
export function addMessage(kind, text, variant) {
  const item = document.createElement("li");
  item.className = `msg msg-${kind}`;
  if (variant) item.classList.add(`msg-${variant}`);

  if (kind === "system") {
    item.textContent = text;
  } else {
    const avatar = kind === "user" ? "Moi" : "IA";
    item.innerHTML = `
      <span class="msg-avatar">${avatar}</span>
      <div class="msg-bubble">
        ${escapeHtml(text)}
        <span class="msg-time">${currentTime()}</span>
      </div>`;
  }

  const log = $("#chat-log");
  log.append(item);
  scrollToBottom(log);
}

function clearChoice() {
  clarification?.choices?.querySelector('[aria-pressed="true"]')?.setAttribute("aria-pressed", "false");
}

// Les choix préparent la réponse. Seul le formulaire peut l'envoyer.
function renderChoices(options) {
  const group = document.createElement("div");
  group.className = "answer-choices";
  group.setAttribute("role", "group");
  group.setAttribute("aria-label", "Choisir une réponse");

  options.forEach(({ label, object_id }, index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.number = index + 1;
    button.textContent = label;
    button.setAttribute("aria-pressed", "false");
    button.addEventListener("click", () => {
      clearChoice();
      button.setAttribute("aria-pressed", "true");
      chatInput.value = label;
      chatInput.focus();
    });
    if (object_id) {
      button.addEventListener("mouseenter", () => previewChoice(object_id));
      button.addEventListener("mouseleave", () => previewChoice(null));
      button.addEventListener("focus", () => previewChoice(object_id));
      button.addEventListener("blur", () => previewChoice(null));
    }
    group.append(button);
  });

  $("#chat-form").before(group);
  return group;
}

export function awaitClarification(question, onAnswer, options = [], { confirmerReponse = false } = {}) {
  resolveClarification();
  setClarificationEnCours(true);
  chatInput.value = "";
  chatInput.placeholder = options.length ? "Ou écrivez votre réponse…" : "Répondre à la question…";
  const choices = options.length ? renderChoices(options) : null;
  addMessage("agent", question, "question");
  clarification = { onAnswer, choices, confirmerReponse };
  setSystem({ agent: "waiting_user" });
  setResult({
    status: "clarification_needed",
    attempts: 0,
    explanation: "Commandes bloquées jusqu’à votre réponse.",
    clarification_question: question,
  });
  chatInput.focus();
}

export function resolveClarification() {
  if (!clarification) return;
  clarification.choices?.remove();
  previewChoice(null);
  chatInput.value = "";
  clarification = null;
  boutonEnvoyer.disabled = false;
  setClarificationEnCours(false);
  chatInput.placeholder = instructionPlaceholder;
  resetResult();
  setSystem({ agent: "thinking" });
}

chatInput.addEventListener("input", clearChoice);

$("#chat-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (boutonEnvoyer.disabled) return;
  const text = chatInput.value.trim();
  if (!text) return;
  if (robotOccupe()) {
    // Le texte reste dans le champ : il partira une fois le robot libre.
    addMessage("system", "Robot occupé : attendez la fin de la mission ou du chargement, ou appuyez sur Arrêt.", "error");
    return;
  }

  addMessage("user", text);
  chatInput.value = "";

  if (clarification) {
    const question = clarification;
    if (question.confirmerReponse) {
      boutonEnvoyer.disabled = true;
      const reponse = await question.onAnswer(text);
      if (!reponse && clarification === question) {
        boutonEnvoyer.disabled = false;
        if (!chatInput.value) chatInput.value = text;
      }
      return;
    }
    resolveClarification();
    question.onAnswer?.(text);
    return;
  }

  envoyerConsigne(text);
});

import { $, currentTime, escapeHtml, scrollToBottom } from "../utils.js";
import { robotOccupe, setClarificationEnCours } from "../scenarios.js";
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

// onAnswer(texte) transmet la réponse et renvoie une valeur vraie si elle est acceptée.
export function awaitClarification(question, onAnswer) {
  resolveClarification();
  setClarificationEnCours(true);
  chatInput.value = "";
  chatInput.placeholder = "Répondre à la question…";
  addMessage("agent", question, "question");
  clarification = { onAnswer };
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
  chatInput.value = "";
  clarification = null;
  boutonEnvoyer.disabled = false;
  setClarificationEnCours(false);
  chatInput.placeholder = instructionPlaceholder;
  resetResult();
  setSystem({ agent: "thinking" });
}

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
    boutonEnvoyer.disabled = true;
    const reponse = await question.onAnswer(text);
    if (!reponse && clarification === question) {
      boutonEnvoyer.disabled = false;
      if (!chatInput.value) chatInput.value = text;
    }
    return;
  }

  envoyerConsigne(text);
});

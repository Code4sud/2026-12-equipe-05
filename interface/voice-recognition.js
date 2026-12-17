/* Dictée de la consigne (bonus voix).

   Web Speech API du navigateur : ni clé, ni requête à écrire. Chrome et Edge
   envoient l'audio à leur service de reconnaissance et renvoient le texte ;
   il faut donc Internet, et un contexte sécurisé (HTTPS ou localhost).
   Firefox ne la gère pas : le bouton micro y est désactivé.

   Le texte dicté remplit le champ de consigne sans l'envoyer : l'opérateur
   relit, corrige si besoin, puis valide avec Entrée ou le bouton d'envoi. */

(() => {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;

  const ui = window.AgentUI;
  const micBtn = document.getElementById("mic-btn");
  const chatInput = document.getElementById("chat-text");

  const ERRORS_FR = {
    "not-allowed": "Micro refusé : autorisez-le dans les paramètres du site, puis réessayez.",
    "service-not-allowed": "Reconnaissance vocale bloquée par le navigateur.",
    "audio-capture": "Aucun micro détecté sur ce poste.",
    "no-speech": "Aucune parole détectée.",
    network: "Reconnaissance vocale indisponible : pas de connexion Internet.",
  };

  if (!Recognition) {
    micBtn.disabled = true;
    micBtn.title = "Dictée indisponible dans ce navigateur (utilisez Chrome ou Edge)";
    window.AgentVoice = { supported: false, start() {}, stop() {} };
    return;
  }

  const recognition = new Recognition();
  recognition.lang = "fr-FR";
  recognition.interimResults = true; // le texte s'affiche pendant qu'on parle
  recognition.continuous = false;    // s'arrête seul après une pause
  recognition.maxAlternatives = 1;

  // Chrome peut terminer une écoute sans résultat ni erreur (micro coupé côté
  // macOS, service vocal muet) : on suit ce qui s'est passé pour ne jamais
  // laisser l'opérateur sans retour.
  const SILENT_END_FR = {
    noAudio:
      "Le micro ne s'est pas ouvert. Sur Mac : Réglages Système › Confidentialité et sécurité › Micro, " +
      "cochez Google Chrome puis relancez-le. Vérifiez aussi l'icône micro dans la barre d'adresse.",
    noResult: "Rien n'a été reconnu. Parlez juste après le clic, puis réessayez.",
  };

  let listening = false;
  let prefix = ""; // texte déjà tapé avant la dictée, conservé devant
  let session = { audio: false, result: false, error: false };

  function setListening(value) {
    listening = value;
    micBtn.classList.toggle("recording", value);
    micBtn.setAttribute("aria-pressed", String(value));
    micBtn.title = value ? "Arrêter la dictée" : "Dicter la consigne (bonus voix)";
  }

  function start() {
    if (listening) return;
    prefix = chatInput.value.trim();
    session = { audio: false, result: false, error: false };
    try {
      recognition.start();
      setListening(true);
    } catch (err) {
      // start() lève InvalidStateError si une écoute est déjà en cours.
      console.warn("[dictée] start() a échoué :", err);
      if (err.name !== "InvalidStateError") {
        ui.addMessage("system", `Impossible de lancer la dictée (${err.name}).`);
      }
    }
  }

  function stop() {
    if (listening) recognition.stop();
  }

  // Trace des événements dans la console (F12) pour diagnostiquer un navigateur.
  ["start", "audiostart", "speechstart", "speechend", "audioend", "nomatch"].forEach((type) =>
    recognition.addEventListener(type, () => console.debug(`[dictée] ${type}`))
  );
  recognition.onaudiostart = () => {
    session.audio = true;
  };

  recognition.onresult = (event) => {
    session.result = true;
    const transcript = Array.from(event.results, (result) => result[0].transcript)
      .join("")
      .trim();
    chatInput.value = [prefix, transcript].filter(Boolean).join(" ");
    chatInput.dispatchEvent(new Event("input", { bubbles: true }));
  };

  recognition.onerror = (event) => {
    session.error = true;
    console.debug(`[dictée] error : ${event.error}`, event.message || "");
    if (event.error === "aborted") return;
    const message = ERRORS_FR[event.error] || `Erreur de reconnaissance vocale (${event.error}).`;
    ui.addMessage("system", message);
  };

  recognition.onend = () => {
    console.debug("[dictée] end", session);
    if (!session.result && !session.error) {
      ui.addMessage("system", session.audio ? SILENT_END_FR.noResult : SILENT_END_FR.noAudio);
    }
    setListening(false);
    chatInput.focus(); // Entrée envoie la consigne dictée
  };

  micBtn.addEventListener("click", () => {
    if (listening) stop();
    else start();
  });

  setListening(false);
  window.AgentVoice = { supported: true, start, stop };
})();

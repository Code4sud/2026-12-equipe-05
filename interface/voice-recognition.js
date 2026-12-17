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

  let listening = false;
  let prefix = ""; // texte déjà tapé avant la dictée, conservé devant

  function setListening(value) {
    listening = value;
    micBtn.classList.toggle("recording", value);
    micBtn.setAttribute("aria-pressed", String(value));
    micBtn.title = value ? "Arrêter la dictée" : "Dicter la consigne (bonus voix)";
  }

  function start() {
    if (listening) return;
    prefix = chatInput.value.trim();
    try {
      recognition.start();
      setListening(true);
    } catch {
      // start() lève une erreur si une écoute est déjà en cours.
    }
  }

  function stop() {
    if (listening) recognition.stop();
  }

  recognition.onresult = (event) => {
    const transcript = Array.from(event.results, (result) => result[0].transcript)
      .join("")
      .trim();
    chatInput.value = [prefix, transcript].filter(Boolean).join(" ");
  };

  recognition.onerror = (event) => {
    if (event.error === "aborted") return;
    const message = ERRORS_FR[event.error] || `Erreur de reconnaissance vocale (${event.error}).`;
    ui.addMessage("system", message);
  };

  recognition.onend = () => {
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

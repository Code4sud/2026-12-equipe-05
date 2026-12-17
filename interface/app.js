/* Console agent — rendu des panneaux.

   Tout passe par l'objet `ui` (exposé en window.AgentUI) : la future couche
   de transport (WebSocket / SSE / polling du backend) n'aura qu'à appeler
   ces méthodes avec les objets de agent/models.py. */

(() => {
  const $ = (selector) => document.querySelector(selector);

  /* =========================================================================
     Libellés et constantes
     ========================================================================= */

  const COLORS = { red: "#ef4444", blue: "#3b82f6", yellow: "#eab308" };
  const UNKNOWN_COLOR = "#8a9a93";

  const COLOR_FR = { red: "rouge", blue: "bleu", yellow: "jaune" };
  const SIZE_FR = { small: "petit", large: "grand" };

  const PHASES = [
    { key: "understand", label: "Compréhension" },
    { key: "perceive", label: "Perception" },
    { key: "plan", label: "Planification" },
    { key: "execute", label: "Exécution" },
    { key: "verify", label: "Vérification" },
  ];

  // Ordre complet des phases, "done" compris, pour savoir où on en est.
  const PHASE_ORDER = [...PHASES.map((phase) => phase.key), "done"];

  const STEP_FR = {
    approach_object: "approche",
    open_gripper: "ouverture pince",
    grasp_object: "saisie",
    lift_object: "levée",
    move_to_destination: "transfert",
    lower_object: "descente",
    release_object: "dépôt",
    verify_result: "contrôle",
  };

  // Libellés des articulations du SO-101.
  const JOINT_FR = {
    shoulder_pan: "Épaule · rotation",
    shoulder_lift: "Épaule · levée",
    elbow_flex: "Coude",
    wrist_flex: "Poignet · flexion",
    wrist_roll: "Poignet · rotation",
    gripper: "Pince",
  };

  // Durée du glissement d'une position d'articulation à la suivante.
  const JOINT_TWEEN_MS = 650;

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
  };

  const RESULT_TITLES = {
    success: "Mission réussie",
    failure: "Mission échouée",
    clarification_needed: "Précision demandée",
  };

  /* =========================================================================
     État de l'interface
     ========================================================================= */

  const state = {
    scene: null,
    plan: null,
    progress: [], // une entrée par action du plan : { status, step }
    system: { agent: "idle", robot: "unknown", vision: "unknown", sandbox: "unknown" },
    phase: null,
    highlightedId: null,
    simulated: false,
    clarification: null, // { onAnswer, choices } tant que les commandes sont bloquées
    pendingCommands: [], // commandes envoyées sans résultat : { id, item }
  };

  // Taille de l'image du dessus, repère des Pixel(u, v).
  // Mise à jour dès que le vrai flux caméra est chargé.
  const topImage = { width: 1280, height: 720 };

  /* =========================================================================
     Utilitaires
     ========================================================================= */

  function currentTime() {
    return new Date().toLocaleTimeString("fr-FR", {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  }

  // Échappe le texte avant de l'insérer dans du HTML.
  function escapeHtml(value) {
    const replacements = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" };
    return String(value).replace(/[&<>"]/g, (char) => replacements[char]);
  }

  function scrollToBottom(element) {
    element.scrollTop = element.scrollHeight;
  }

  function findObject(id) {
    return state.scene?.objects.find((object) => object.id === id);
  }

  function findPlatform(id) {
    return state.scene?.platforms.find((platform) => platform.id === id);
  }

  // "cube petit bleu", "balle petit jaune"…
  function describeObject(id) {
    const object = findObject(id);
    if (!object) return id;

    const words = [
      object.type === "ball" ? "balle" : "cube",
      SIZE_FR[object.size],
      COLOR_FR[object.color],
    ];
    return words.filter(Boolean).join(" ");
  }

  // "plateau rouge"
  function describePlatform(id) {
    const platform = findPlatform(id);
    return platform ? `plateau ${COLOR_FR[platform.color]}` : id;
  }

  // "0.21, 0.08" ou "non calibré"
  function formatPosition(position) {
    if (!position) return "non calibré";
    return `${position.x.toFixed(2)}, ${position.y.toFixed(2)}`;
  }

  /* =========================================================================
     Conversation
     ========================================================================= */

  // kind : user | agent | system
  // variant (agent seulement) : progress | question | error
  function addMessage(kind, text, variant) {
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

  function previewChoice(objectId) {
    document.querySelectorAll(".det-object").forEach((box) => {
      box.classList.toggle("is-preview", Boolean(objectId) && box.dataset.objectId === objectId);
    });
  }

  function clearChoice() {
    state.clarification?.choices?.querySelector('[aria-pressed="true"]')?.setAttribute("aria-pressed", "false");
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

  function awaitClarification(question, onAnswer, options = []) {
    stopDemo();
    resolveClarification();
    scenarioSelect.disabled = true;
    $("#demo-btn").disabled = true;
    chatInput.value = "";
    chatInput.placeholder = options.length ? "Ou écrivez votre réponse…" : "Répondre à la question…";
    const choices = options.length ? renderChoices(options) : null;
    addMessage("agent", question, "question");
    state.clarification = { onAnswer, choices };
    setSystem({ agent: "waiting_user" });
    setResult({
      status: "clarification_needed",
      attempts: 0,
      explanation: "Commandes bloquées jusqu’à votre réponse.",
      clarification_question: question,
    });
    chatInput.focus();
  }

  function resolveClarification() {
    if (!state.clarification) return;
    state.clarification.choices?.remove();
    previewChoice(null);
    chatInput.value = "";
    state.clarification = null;
    scenarioSelect.disabled = false;
    $("#demo-btn").disabled = false;
    chatInput.placeholder = instructionPlaceholder;
    $("#mission-result").hidden = true;
    setSystem({ agent: "thinking" });
  }

  // La phase en cours s'affiche dans le plan d'action (étapes et statut).
  function setPhase(phase) {
    state.phase = phase;
    renderPlan();
  }

  /* =========================================================================
     Journal : décision, commande, résultat, vérification.
     Tout le texte affiché est construit ici à partir des champs de
     l'événement (identifiants, nombres, codes) : aucun texte libre venu
     de l'extérieur n'est inséré tel quel, et tout est échappé.
     ========================================================================= */

  // Motifs d'une décision (champ `reason` d'un événement "plan").
  const REASON_FR = {
    instruction: "destination indiquée dans la consigne",
    clarification: "cube choisi après précision de l’utilisateur",
    same_color: "plateau de la même couleur",
    retry_higher_approach: "nouvelle tentative, approche plus haute",
  };

  // Contrôles d'une vérification (champ `check`).
  const CHECK_FR = {
    object_on_platform: "objet sur le plateau",
    cubes_sorted: "cubes rangés",
  };

  // Compteurs du journal, affichés en tête du panneau.
  const journal = { commands: 0, failures: 0 };

  // "0.21", "60", "-57"
  function formatNumber(value) {
    return String(Number(value.toFixed(3)));
  }

  // Valeur lisible : identifiant de la scène décrit, nombre arrondi, sinon texte brut.
  function describeValue(value) {
    if (value === null || value === undefined) return "rien";
    if (typeof value === "number") return formatNumber(value);
    if (typeof value === "boolean") return value ? "oui" : "non";
    if (typeof value === "object") {
      return Object.entries(value).map(([key, item]) => `${key}=${describeValue(item)}`).join(", ");
    }
    if (findObject(value)) return describeObject(value);
    if (findPlatform(value)) return describePlatform(value);
    return String(value);
  }

  // "move_pose(x=0.21, y=0.08, z=0.12)"
  function formatCall(tool, args = {}) {
    const list = Object.entries(args).map(([key, value]) => `${key}=${describeValue(value)}`);
    return `${tool}(${list.join(", ")})`;
  }

  // Code connu traduit, sinon le code lui-même.
  function codeLabel(labels, code) {
    return labels[code] || code;
  }

  function actionNumber(event) {
    return Number.isInteger(event.action) ? ` · action ${event.action + 1}` : "";
  }

  // Une ligne du journal : icône, type, heure, puis le contenu.
  function logEntry(type, kind, body, status) {
    const time = currentTime();
    const item = document.createElement("li");
    item.title = time;
    item.className = "log-entry";
    item.dataset.type = type;
    if (status) item.dataset.status = status;
    item.innerHTML = `
      <span class="log-icon" aria-hidden="true"></span>
      <span class="log-kind">${escapeHtml(kind)}</span>
      <span class="log-time">${time}</span>
      <span class="log-body">${body}</span>`;

    const log = $("#event-log");
    log.append(item);
    scrollToBottom(log);
  }

  // { type: "plan", action, object_id, destination_id, reason, attempt }
  function logPlan(event) {
    let body = escapeHtml(actionLabel(event.object_id, event.destination_id));
    const notes = [];
    if (event.reason) notes.push(codeLabel(REASON_FR, event.reason));
    if (event.attempt > 1) notes.push(`tentative ${event.attempt}`);
    if (notes.length) body += `<small>${escapeHtml(notes.join(" · "))}</small>`;

    logEntry("plan", `Décision${actionNumber(event)}`, body);
  }

  // { type: "command", id, action, step, tool, args }
  function logCommand(event) {
    // Une ligne par commande : l'étape tient lieu de type, l'heure passe en infobulle.
    const step = event.step ? codeLabel(STEP_FR, event.step) : "commande";
    const body = `<code>${escapeHtml(formatCall(event.tool, event.args))}</code>`;
    const item = logEntry("command", step, body, "pending");
    state.pendingCommands.push({ id: event.id, item });
    journal.commands += 1;
    renderJournalMeta();
  }

  // Commande visée par un résultat : même id, sinon la dernière en attente.
  function takePendingCommand(commandId) {
    const pending = state.pendingCommands;
    const index = commandId === undefined
      ? pending.length - 1
      : pending.findIndex((command) => command.id === commandId);
    if (index < 0) return null;
    return pending.splice(index, 1)[0].item;
  }

  // { type: "command_result", command_id, success, error_message }
  function logCommandResult(event) {
    const ok = event.success === true;
    const item = takePendingCommand(event.command_id)
      || logEntry("command_result", "Résultat", "");

    item.dataset.status = ok ? "ok" : "error";
    const result = document.createElement("span");
    result.className = "log-result";
    result.textContent = ok ? "success" : `échec : ${event.error_message || "sans message"}`;
    item.querySelector(".log-body").append(result);

    if (!ok) journal.failures += 1;
    renderJournalMeta();
  }

  // { type: "verification", action, object_id, check, expected, observed, ok }
  function logVerification(event) {
    const subject = event.object_id
      ? describeObject(event.object_id)
      : codeLabel(CHECK_FR, event.check || "contrôle");
    const verdict = event.ok ? "ok" : "ko";
    const body = `${escapeHtml(subject)}
      <span class="log-compare">
        attendu <b>${escapeHtml(describeValue(event.expected))}</b>
        · observé <b>${escapeHtml(describeValue(event.observed))}</b>
      </span>
      <span class="log-result">${verdict}</span>`;

    logEntry("verification", `Vérification${actionNumber(event)}`, body, event.ok ? "ok" : "error");
  }

  const EVENT_RENDERERS = {
    plan: logPlan,
    command: logCommand,
    command_result: logCommandResult,
    verification: logVerification,
  };

  // Point d'entrée du journal : un événement structuré (voir interface/README.md).
  function logEvent(event) {
    const render = EVENT_RENDERERS[event?.type];
    if (!render) {
      console.warn("Événement de journal ignoré :", event);
      return;
    }
    render(event);
  }

  function renderJournalMeta() {
    const failures = journal.failures ? ` · ${journal.failures} échec(s)` : "";
    $("#log-meta").textContent = journal.commands
      ? `${journal.commands} commande(s)${failures}`
      : "";
  }

  function resetJournal() {
    state.pendingCommands = [];
    journal.commands = 0;
    journal.failures = 0;
    $("#event-log").innerHTML = "";
    renderJournalMeta();
  }

  /* =========================================================================
     Perception : détections sur l'image et liste de la scène
     ========================================================================= */

  // Un cadre de détection positionné en % de l'image du dessus.
  const simulationImage = { width: 1280, height: 720 };

  function setSimulation(caption) {
    state.simulated = Boolean(caption);
    $(".panel-vision").classList.toggle("is-simulation", state.simulated);
    $("#simulation-caption").textContent = caption || "";
  }

  function moveHighlight(pixel, duration) {
    const box = $(".camera-overlay .is-target");
    if (!box) return;
    box.style.transition = `left ${duration}ms ease-in-out, top ${duration}ms ease-in-out`;
    box.style.left = `${(pixel.u / simulationImage.width) * 100}%`;
    box.style.top = `${(pixel.v / simulationImage.height) * 100}%`;
  }

  function detectionBox(item, sizePercent, kind) {
    if (!item.pixel) return "";

    const image = state.simulated ? simulationImage : topImage;
    const left = (item.pixel.u / image.width) * 100;
    const top = (item.pixel.v / image.height) * 100;
    const color = COLORS[item.color] || UNKNOWN_COLOR;
    const isPlatform = kind === "platform";
    let label = isPlatform ? item.id.replace("platform_", "plateau ") : item.id;
    if (state.simulated) label = isPlatform ? describePlatform(item.id) : `cube ${COLOR_FR[item.color]}`;

    const classes = ["det", `det-${kind}`];
    if (item.id === state.highlightedId) classes.push("is-target");

    const style = [
      `left: ${left}%`,
      `top: ${top}%`,
      `width: ${sizePercent}%`,
      "aspect-ratio: 1",
      `color: ${color}`,
    ].join("; ");

    return `
      <div class="${classes.join(" ")}" data-object-id="${escapeHtml(item.id)}" style="${style}">
        <span><b>${escapeHtml(label)}</b></span>
      </div>`;
  }

  function renderOverlay() {
    const overlay = $('.camera[data-cam="top"] .camera-overlay');
    if (!state.scene) {
      overlay.innerHTML = "";
      return;
    }

    const platformBoxes = state.scene.platforms
      .map((platform) => detectionBox(platform, 15, "platform"));

    const objectBoxes = state.scene.objects
      .map((object) => detectionBox(object, object.size === "large" ? 7 : 5, "object"));

    overlay.innerHTML = [...platformBoxes, ...objectBoxes].join("");
  }

  function sceneObjectRow(object) {
    const color = COLORS[object.color] || UNKNOWN_COLOR;
    const shape = object.type === "ball" ? "border-radius: 50%;" : "";

    return `
      <li>
        <span class="swatch" style="background: ${color}; ${shape}"></span>
        ${escapeHtml(describeObject(object.id))}
        <span class="meta">${formatPosition(object.position)}</span>
      </li>`;
  }

  function scenePlatformRow(platform) {
    const color = COLORS[platform.color] || UNKNOWN_COLOR;

    return `
      <li>
        <span class="swatch" style="outline: 1px dashed ${color}; background: transparent;"></span>
        ${escapeHtml(describePlatform(platform.id))}
        <span class="meta">${formatPosition(platform.position)}</span>
      </li>`;
  }

  function renderSceneList() {
    const list = $("#scene-list");
    const meta = $("#scene-meta");
    if (!state.scene) {
      list.innerHTML = `<li class="empty">Aucune scène perçue.</li>`;
      meta.textContent = "";
      return;
    }

    const { objects, platforms } = state.scene;
    list.innerHTML = [...objects.map(sceneObjectRow), ...platforms.map(scenePlatformRow)].join("");
    meta.textContent = `${objects.length} objet(s) · ${platforms.length} plateau(x)`;
  }

  function setScene(scene) {
    state.scene = scene;
    renderOverlay();
    renderSceneList();
    setSystem({ vision: "ready" });
  }

  // Met un objet en évidence sur l'image (celui que le robot manipule).
  function highlight(id) {
    state.highlightedId = id;
    renderOverlay();
  }

  /* =========================================================================
     Caméras
     ========================================================================= */

  // Affiche une image dans une vue caméra (URL ou data URL) ; null = pas de flux.
  // L'image est chargée hors écran puis échangée, pour éviter le clignotement.
  function setCamera(cam, src, { onload, onerror } = {}) {
    const figure = $(`.camera[data-cam="${cam}"]`);
    if (!figure) return;

    const img = figure.querySelector("img");
    const placeholder = figure.querySelector(".camera-empty");

    if (!src) {
      img.hidden = true;
      placeholder.hidden = false;
      return;
    }

    const nextFrame = new Image();

    nextFrame.onload = () => {
      const { naturalWidth: width, naturalHeight: height } = nextFrame;

      img.src = nextFrame.src;
      img.hidden = false;
      placeholder.hidden = true;

      // Proportions de la vue ; la caméra du dessus dimensionne toute la scène.
      figure.style.setProperty("--ar", width / height);
      if (cam === "top") $("#stage").style.setProperty("--ar", width / height);

      // Les détections sont en pixels : on recale si la taille réelle diffère.
      const sizeChanged = width !== topImage.width || height !== topImage.height;
      if (cam === "top" && sizeChanged) {
        topImage.width = width;
        topImage.height = height;
        if (!state.simulated) renderOverlay();
      }

      if (onload) onload(nextFrame);
    };

    nextFrame.onerror = () => {
      if (onerror) onerror();
    };

    nextFrame.src = src;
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

  // "Déplacer cube petit bleu → plateau bleu"
  function actionLabel(objectId, destinationId) {
    const verb = destinationId ? "Déplacer" : "Saisir";
    const label = `${verb} ${describeObject(objectId)}`;
    return destinationId ? `${label} → ${describePlatform(destinationId)}` : label;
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
      detail = `${stepName} · ${stepNumber}/${action.steps.length}`;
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

  function setPlan(plan) {
    state.plan = plan;
    state.progress = plan.actions.map(() => ({ status: "pending" }));
    renderPlan();
  }

  function setActiveAction(index, step) {
    state.progress[index] = { status: "running", step };
    renderPlan();
  }

  function completeAction(index) {
    state.progress[index] = { status: "done" };
    renderPlan();
  }

  function failAction(index) {
    state.progress[index] = { status: "failed" };
    renderPlan();
  }

  /* =========================================================================
     État du système
     ========================================================================= */

  function statusPill(key) {
    const badge = SYSTEM_BADGES[key];
    const value = state.system[key];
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

  // changes : { agent, robot, vision, sandbox } (clés de SYSTEM_BADGES)
  function setSystem(changes) {
    Object.assign(state.system, changes);
    renderSystem();
  }

  // id : "sandbox" ; status : ok | error | unknown
  function setConnection(id, status) {
    setSystem({ [id]: status });
  }

  /* =========================================================================
     Articulations : chaque nouvelle position glisse depuis la précédente
     ========================================================================= */

  const shownJoints = {}; // nom → valeur affichée (radians)
  let jointFrame = null;

  function jointPercent(joint, value) {
    const percent = ((value - joint.min) / (joint.max - joint.min)) * 100;
    return Math.min(100, Math.max(0, percent));
  }

  function renderJointRows(joints) {
    $("#joints").innerHTML = joints.map((joint) => `
      <li data-joint="${escapeHtml(joint.name)}">
        <span class="name">${escapeHtml(JOINT_FR[joint.name] || joint.name)}</span>
        <span class="bar"><span class="fill"></span><span class="knob"></span></span>
        <span class="meta"></span>
      </li>`).join("");
  }

  // Barre remplie depuis le zéro de l'articulation jusqu'à la valeur.
  function drawJoint(joint, value) {
    const row = $(`#joints [data-joint="${joint.name}"]`);
    if (!row) return;

    const percent = jointPercent(joint, value);
    const zero = jointPercent(joint, 0);
    const fill = row.querySelector(".fill");
    fill.style.left = `${Math.min(zero, percent)}%`;
    fill.style.width = `${Math.abs(percent - zero)}%`;
    row.querySelector(".knob").style.left = `${percent}%`;

    const degrees = Math.round((value * 180) / Math.PI);
    row.querySelector(".meta").textContent = `${degrees}°`;
  }

  // joints : [{ name, value, min, max }], valeurs en radians.
  function setJoints(joints) {
    const knownRows = joints.every((joint) => $(`#joints [data-joint="${joint.name}"]`));
    if (!knownRows) renderJointRows(joints);

    const start = Object.fromEntries(
      joints.map((joint) => [joint.name, shownJoints[joint.name] ?? joint.value])
    );
    const startedAt = performance.now();

    cancelAnimationFrame(jointFrame);

    function frame(now) {
      const t = Math.min(1, (now - startedAt) / JOINT_TWEEN_MS);
      const eased = 1 - (1 - t) ** 3;

      joints.forEach((joint) => {
        const from = start[joint.name];
        const value = from + (joint.value - from) * eased;
        shownJoints[joint.name] = value;
        drawJoint(joint, value);
      });

      if (t < 1) jointFrame = requestAnimationFrame(frame);
    }

    jointFrame = requestAnimationFrame(frame);
  }

  /* =========================================================================
     Résultat : bandeau par-dessus la caméra
     ========================================================================= */

  // Affiche un MissionResult.
  function setResult(result) {
    const box = $("#mission-result");
    let title = RESULT_TITLES[result.status];
    if (result.attempts) {
      title += ` · ${result.attempts} tentative${result.attempts > 1 ? "s" : ""}`;
    }

    let html = `<strong>${title}</strong>${escapeHtml(result.explanation)}`;
    if (result.last_error) {
      html += `<br><small>Dernière erreur : ${escapeHtml(result.last_error)}</small>`;
    }
    if (result.clarification_question) {
      html += `<br><em>${escapeHtml(result.clarification_question)}</em>`;
    }

    box.hidden = false;
    box.dataset.status = result.status;
    box.innerHTML = html;
  }

  /* =========================================================================
     Mission et remise à zéro
     ========================================================================= */

  function findScenario(id) {
    return MOCK.SCENARIOS.find((scenario) => scenario.id === id);
  }

  function setMission(id) {
    const scenario = findScenario(id);
    $("#mission-title").textContent = scenario ? `Mission ${scenario.label}` : "Mission libre";
    $("#scenario-select").value = id;
  }

  function reset() {
    resolveClarification();
    setSimulation(null);
    state.scene = null;
    state.plan = null;
    state.progress = [];
    state.phase = null;
    state.highlightedId = null;

    $("#chat-log").innerHTML = "";
    resetJournal();
    $("#mission-result").hidden = true;

    renderOverlay();
    renderSceneList();
    renderPlan();
    setSystem({ agent: "idle", vision: "unknown" });
  }

  /* =========================================================================
     API publique
     ========================================================================= */

  const ui = {
    addMessage,
    awaitClarification,
    resolveClarification,
    logEvent,
    setPhase,
    setScene,
    highlight,
    setSimulation,
    moveHighlight,
    setCamera,
    setPlan,
    setActiveAction,
    completeAction,
    failAction,
    setSystem,
    setConnection,
    setJoints,
    setResult,
    setMission,
    reset,
  };
  window.AgentUI = ui;

  /* =========================================================================
     Interactions
     ========================================================================= */

  const scenarioSelect = $("#scenario-select");
  const chatInput = $("#chat-text");
  const instructionPlaceholder = chatInput.placeholder;

  const scenarioOptions = MOCK.SCENARIOS.map(
    (scenario) => `<option value="${scenario.id}">${escapeHtml(scenario.label)}</option>`
  );
  scenarioSelect.innerHTML = `<option value="">Mission libre</option>${scenarioOptions.join("")}`;

  // Choisir un scénario pré-remplit la consigne correspondante.
  scenarioSelect.addEventListener("change", () => {
    if (demoTimers.length) {
      stopDemo();
      reset();
      setSystem({ robot: "idle" });
      setJoints(MOCK.JOINTS);
    }
    setMission(scenarioSelect.value);
    const scenario = findScenario(scenarioSelect.value);
    chatInput.value = scenario ? scenario.prompt : "";
    chatInput.focus();
  });

  chatInput.addEventListener("input", clearChoice);

  $("#chat-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const text = chatInput.value.trim();
    if (!text) return;

    addMessage("user", text);
    chatInput.value = "";

    if (state.clarification) {
      const { onAnswer } = state.clarification;
      resolveClarification();
      onAnswer?.(text);
      return;
    }

    // TODO : envoyer la consigne au backend agent
    addMessage("system", "Backend agent non branché : consigne non envoyée.");
  });

  $("#overlay-toggle").addEventListener("change", (event) => {
    $('.camera[data-cam="top"] .camera-overlay').hidden = !event.target.checked;
  });

  // Démo factice : chaque étape de MOCK.DEMO est programmée avec setTimeout.
  let demoTimers = [];

  function stopDemo() {
    demoTimers.forEach(clearTimeout);
    demoTimers = [];
  }

  function playDemo(steps) {
    stopDemo();
    demoTimers = steps.map(([delayMs, run]) => setTimeout(run, delayMs));
  }

  $("#demo-btn").addEventListener("click", () => {
    chatInput.value = "";
    playDemo(MOCK.DEMO(ui, scenarioSelect.value, playDemo));
  });

  $("#estop-btn").addEventListener("click", () => {
    stopDemo();
    resolveClarification();
    if (state.simulated) {
      $(".camera-overlay .is-target")?.getAnimations().forEach((animation) => animation.pause());
      setSimulation("Arrêt d’urgence");
    }
    // TODO : appeler l'arrêt d'urgence du backend (robot.safety.emergency_stop)
    setSystem({ agent: "error", robot: "stopped" });
    addMessage("agent", "Arrêt d'urgence déclenché : toutes les commandes sont coupées.", "error");
  });

  /* =========================================================================
     Démarrage
     ========================================================================= */

  reset();
  setJoints(MOCK.JOINTS);
  addMessage("system", "Choisissez S1, S3 ou S9, puis « Rejouer une démo ». Par défaut, la démo joue S3.");
})();

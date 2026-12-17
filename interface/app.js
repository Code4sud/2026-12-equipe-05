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

  // Badges de l'état du système : pour chaque valeur, un libellé et un ton
  // (ok, info, warn, error, ou null pour neutre).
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
    api: {
      title: "API REST",
      states: {
        connected: { label: "Connectée", tone: "ok" },
        disconnected: { label: "Déconnectée", tone: "error" },
        unknown: { label: "Inconnue", tone: null },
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
  };

  const SANDBOX_LABELS = {
    ok: "Sandbox connectée",
    error: "Sandbox injoignable",
    unknown: "Sandbox inconnue",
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
    system: { agent: "idle", robot: "unknown", api: "unknown", vision: "unknown" },
    phase: null,
    highlightedId: null,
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

  /* =========================================================================
     Raisonnement
     ========================================================================= */

  function renderPhases() {
    const activeIndex = state.phase === "done"
      ? PHASES.length
      : PHASES.findIndex((phase) => phase.key === state.phase);

    $("#phase-track").innerHTML = PHASES.map((phase, index) => {
      let cssClass = "";
      if (index < activeIndex) cssClass = "is-done";
      if (index === activeIndex) cssClass = "is-active";
      return `<span class="phase ${cssClass}">${phase.label}</span>`;
    }).join("");
  }

  function setPhase(phase) {
    state.phase = phase;
    renderPhases();
    renderPlan();
  }

  // `html` peut contenir des balises <code> : le texte vient de l'agent,
  // jamais directement de l'utilisateur.
  function addThought(phaseKey, html, level) {
    const phase = PHASES.find((p) => p.key === phaseKey);

    const item = document.createElement("li");
    item.className = "cot-item";
    if (level) item.dataset.level = level;
    item.innerHTML = `
      <span class="cot-time">${currentTime()}</span>
      <span class="cot-phase">${phase ? phase.label : phaseKey}</span>
      <span class="cot-text">${html}</span>`;

    const log = $("#cot-log");
    log.append(item);
    scrollToBottom(log);
  }

  /* =========================================================================
     Perception : détections sur l'image et liste de la scène
     ========================================================================= */

  // Un cadre de détection positionné en % de l'image du dessus.
  function detectionBox(item, sizePercent, kind) {
    if (!item.pixel) return "";

    const left = (item.pixel.u / topImage.width) * 100;
    const top = (item.pixel.v / topImage.height) * 100;
    const color = COLORS[item.color] || UNKNOWN_COLOR;
    const isPlatform = kind === "platform";
    const label = isPlatform ? item.id.replace("platform_", "plateau ") : item.id;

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
      <div class="${classes.join(" ")}" style="${style}">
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
    if (!state.scene) {
      list.innerHTML = `<li class="empty">Aucune scène perçue.</li>`;
      return;
    }

    const objectRows = state.scene.objects.map(sceneObjectRow);
    const platformRows = state.scene.platforms.map(scenePlatformRow);
    list.innerHTML = [...objectRows, ...platformRows].join("");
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
      figure.style.aspectRatio = `${width} / ${height}`;

      // Les détections sont en pixels : on recale si la taille réelle diffère.
      const sizeChanged = width !== topImage.width || height !== topImage.height;
      if (cam === "top" && sizeChanged) {
        topImage.width = width;
        topImage.height = height;
        renderOverlay();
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

  // Étape du plan correspondant à une PlanAction.
  function actionStep(action, index) {
    const progress = state.progress[index] || { status: "pending" };

    const verb = action.destination_id ? "Déplacer" : "Saisir";
    let label = `${verb} ${describeObject(action.object_id)}`;
    if (action.destination_id) {
      label += ` → ${describePlatform(action.destination_id)}`;
    }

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

    $("#plan-steps").innerHTML = steps.map(planStepItem).join("");

    const doneCount = steps.filter((step) => step.status === "done").length;
    const percent = Math.round((doneCount / steps.length) * 100);
    $("#plan-progress").style.width = `${percent}%`;
    $("#plan-progress-label").textContent = `${percent} %`;

    $("#plan-meta").textContent = state.plan
      ? `${state.plan.actions.length} action(s)`
      : "Aucun plan";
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

  function badgeRow(key) {
    const badge = SYSTEM_BADGES[key];
    const value = state.system[key];
    const { label, tone } = badge.states[value] || { label: value, tone: null };
    const toneAttribute = tone ? ` data-tone="${tone}"` : "";

    return `
      <dt>${badge.title}</dt>
      <dd><span class="badge"${toneAttribute}>${escapeHtml(label)}</span></dd>`;
  }

  function renderSystem() {
    $("#system-badges").innerHTML = Object.keys(SYSTEM_BADGES).map(badgeRow).join("");
  }

  function setSystem(changes) {
    Object.assign(state.system, changes);
    renderSystem();
  }

  // status : ok | error | unknown
  function setConnection(id, status) {
    const pill = $(`#conn-${id}`);
    pill.dataset.status = status;
    pill.querySelector("span").textContent = SANDBOX_LABELS[status] || SANDBOX_LABELS.unknown;
  }

  function jointRow(joint) {
    const percent = ((joint.value - joint.min) / (joint.max - joint.min)) * 100;

    return `
      <li>
        <span class="name">${joint.name}</span>
        <span class="bar"><span style="left: ${percent}%"></span></span>
        <span class="meta">${joint.value.toFixed(2)}</span>
      </li>`;
  }

  function setJoints(joints) {
    $("#joints").innerHTML = joints.map(jointRow).join("");
  }

  // Affiche un MissionResult.
  function setResult(result) {
    const box = $("#mission-result");
    const title = `${RESULT_TITLES[result.status]} · ${result.attempts} tentative(s)`;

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
    state.scene = null;
    state.plan = null;
    state.progress = [];
    state.phase = null;
    state.highlightedId = null;

    $("#chat-log").innerHTML = "";
    $("#cot-log").innerHTML = "";
    $("#mission-result").hidden = true;

    renderOverlay();
    renderSceneList();
    renderPlan();
    renderPhases();
    setSystem({ agent: "idle", vision: "unknown" });
  }

  /* =========================================================================
     API publique
     ========================================================================= */

  const ui = {
    addMessage,
    addThought,
    setPhase,
    setScene,
    highlight,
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

  const scenarioOptions = MOCK.SCENARIOS.map(
    (scenario) => `<option value="${scenario.id}">${escapeHtml(scenario.label)}</option>`
  );
  scenarioSelect.innerHTML = `<option value="">Mission libre</option>${scenarioOptions.join("")}`;

  // Choisir un scénario pré-remplit la consigne correspondante.
  scenarioSelect.addEventListener("change", () => {
    setMission(scenarioSelect.value);
    const scenario = findScenario(scenarioSelect.value);
    chatInput.value = scenario ? scenario.prompt : "";
    chatInput.focus();
  });

  $("#chat-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const text = chatInput.value.trim();
    if (!text) return;

    addMessage("user", text);
    chatInput.value = "";

    // TODO : envoyer la consigne au backend agent
    addMessage("system", "Backend agent non branché : consigne non envoyée.");
  });

  $("#mic-btn").addEventListener("click", (event) => {
    // TODO : reconnaissance vocale (bonus) ; pour l'instant, état visuel seulement
    event.currentTarget.classList.toggle("recording");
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

  $("#demo-btn").addEventListener("click", () => {
    stopDemo();
    demoTimers = MOCK.DEMO(ui).map(([delayMs, run]) => setTimeout(run, delayMs));
  });

  $("#estop-btn").addEventListener("click", () => {
    stopDemo();
    // TODO : appeler l'arrêt d'urgence du backend (robot.safety.emergency_stop)
    setSystem({ agent: "error", robot: "stopped" });
    addMessage("agent", "Arrêt d'urgence déclenché : toutes les commandes sont coupées.", "error");
    addThought(state.phase || "execute", "Arrêt d'urgence demandé par l'opérateur.", "error");
  });

  /* =========================================================================
     Démarrage
     ========================================================================= */

  reset();
  setJoints(MOCK.JOINTS);
  addMessage("system", "Interface prête. « Rejouer une démo » montre une mission S3 factice.");
})();

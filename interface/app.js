/* Console agent — rendu des panneaux.
   Tout passe par l'objet `ui` (exposé en window.AgentUI) : la future couche
   de transport (WebSocket / SSE / polling du backend) n'aura qu'à appeler
   ces méthodes avec les objets de agent/models.py. */

(() => {
  const $ = (sel) => document.querySelector(sel);
  // Taille de l'image du dessus, repère des Pixel(u, v). Mise à jour au chargement du flux réel.
  let IMG_W = 1280, IMG_H = 720;

  const COLORS = { red: "#ef4444", blue: "#3b82f6", yellow: "#eab308" };
  const COLOR_FR = { red: "rouge", blue: "bleu", yellow: "jaune" };
  const SIZE_FR = { small: "petit", large: "grand" };

  const PHASES = [
    ["understand", "Compréhension"],
    ["perceive", "Perception"],
    ["plan", "Planification"],
    ["execute", "Exécution"],
    ["verify", "Vérification"],
  ];
  const PHASE_LABEL = Object.fromEntries(PHASES);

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

  // Libellé + ton des badges d'état
  const SYSTEM_STATES = {
    agent: {
      idle: ["En attente", null], thinking: ["Réflexion", "info"], executing: ["Exécution", "ok"],
      verifying: ["Vérification", "info"], waiting_user: ["Question", "warn"], done: ["Terminé", "ok"], error: ["Erreur", "error"],
    },
    robot: {
      idle: ["Immobile", null], moving: ["En mouvement", "info"], stopped: ["Arrêté", "warn"], error: ["Erreur", "error"], unknown: ["Inconnu", null],
    },
    api: {
      connected: ["Connectée", "ok"], disconnected: ["Déconnectée", "error"], unknown: ["Inconnue", null],
    },
    vision: {
      ready: ["Prête", "ok"], busy: ["Analyse", "info"], unknown: ["Inconnue", null],
    },
  };
  const SYSTEM_LABEL = { agent: "Agent", robot: "Robot", api: "API REST", vision: "Vision" };

  const state = {
    scene: null,
    plan: null,
    progress: [], // par action : { status, step }
    system: { agent: "idle", robot: "unknown", api: "unknown", vision: "unknown" },
    phase: null,
    highlighted: null,
  };

  const now = () => new Date().toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const scrollEnd = (el) => { el.scrollTop = el.scrollHeight; };

  function describeObject(id) {
    const o = state.scene?.objects.find((x) => x.id === id);
    if (!o) return id;
    const kind = o.type === "ball" ? "balle" : "cube";
    return [kind, o.size && SIZE_FR[o.size], o.color && COLOR_FR[o.color]].filter(Boolean).join(" ");
  }
  function describePlatform(id) {
    const p = state.scene?.platforms.find((x) => x.id === id);
    return p ? `plateau ${COLOR_FR[p.color]}` : id;
  }

  /* ---------- Conversation ---------- */
  // kind : user | agent | system ; variant (agent) : progress | question | error
  function addMessage(kind, text, variant) {
    const li = document.createElement("li");
    li.className = `msg msg-${kind}` + (variant ? ` msg-${variant}` : "");
    if (kind === "system") {
      li.textContent = text;
    } else {
      li.innerHTML = `<span class="msg-avatar">${kind === "user" ? "Moi" : "IA"}</span>
        <div class="msg-bubble">${esc(text)}<span class="msg-time">${now()}</span></div>`;
    }
    $("#chat-log").append(li);
    scrollEnd($("#chat-log"));
  }

  /* ---------- Raisonnement ---------- */
  function renderPhases() {
    const idx = state.phase === "done" ? PHASES.length : PHASES.findIndex(([k]) => k === state.phase);
    $("#phase-track").innerHTML = PHASES.map(([, label], i) => {
      const cls = i < idx ? "is-done" : i === idx ? "is-active" : "";
      return `<span class="phase ${cls}">${label}</span>`;
    }).join("");
  }
  function setPhase(phase) { state.phase = phase; renderPhases(); renderPlan(); }

  // text peut contenir <code> : il vient de l'agent, pas de l'utilisateur
  function addThought(phase, html, level) {
    const li = document.createElement("li");
    li.className = "cot-item";
    if (level) li.dataset.level = level;
    li.innerHTML = `<span class="cot-time">${now()}</span><span class="cot-phase">${PHASE_LABEL[phase] || phase}</span><span class="cot-text">${html}</span>`;
    $("#cot-log").append(li);
    scrollEnd($("#cot-log"));
  }

  /* ---------- Perception ---------- */
  function renderOverlay() {
    const overlay = document.querySelector('.camera[data-cam="top"] .camera-overlay');
    if (!state.scene) { overlay.innerHTML = ""; return; }
    const box = (item, size, cls) => {
      if (!item.pixel) return "";
      const left = (item.pixel.u / IMG_W) * 100, top = (item.pixel.v / IMG_H) * 100;
      const label = cls.includes("platform") ? item.id.replace("platform_", "plateau ") : item.id;
      const target = item.id === state.highlighted ? " is-target" : "";
      return `<div class="det ${cls}${target}" style="left:${left}%;top:${top}%;width:${size}%;aspect-ratio:1;color:${COLORS[item.color] || "#a3a9b7"}">
        <span><b>${esc(label)}</b></span></div>`;
    };
    overlay.innerHTML =
      state.scene.platforms.map((p) => box(p, 15, "det-platform")).join("") +
      state.scene.objects.map((o) => box(o, o.size === "large" ? 7 : 5, "det-object")).join("");
  }

  function renderSceneList() {
    const el = $("#scene-list");
    if (!state.scene) { el.innerHTML = `<li class="empty">Aucune scène perçue.</li>`; return; }
    const pos = (p) => (p ? `${p.x.toFixed(2)}, ${p.y.toFixed(2)}` : "non calibré");
    el.innerHTML =
      state.scene.objects.map((o) => `<li><span class="swatch" style="background:${COLORS[o.color] || "#6d7482"}${o.type === "ball" ? ";border-radius:50%" : ""}"></span>${esc(describeObject(o.id))}<span class="meta">${pos(o.position)}</span></li>`).join("") +
      state.scene.platforms.map((p) => `<li><span class="swatch" style="outline:1px dashed ${COLORS[p.color]};background:transparent"></span>${esc(describePlatform(p.id))}<span class="meta">${pos(p.position)}</span></li>`).join("");
  }

  function setScene(scene) {
    state.scene = scene;
    renderOverlay();
    renderSceneList();
    setSystem({ vision: "ready" });
  }
  function highlight(id) { state.highlighted = id; renderOverlay(); }

  // Affiche une image dans une vue caméra (URL ou data URL). null = pas de flux.
  // L'image est chargée hors écran puis échangée : pas de clignotement.
  function setCamera(cam, src, { onload, onerror } = {}) {
    const fig = document.querySelector(`.camera[data-cam="${cam}"]`);
    if (!fig) return;
    const img = fig.querySelector("img");
    const empty = fig.querySelector(".camera-empty");
    if (!src) { img.hidden = true; empty.hidden = false; return; }
    const next = new Image();
    next.onload = () => {
      img.src = next.src;
      img.hidden = false;
      empty.hidden = true;
      fig.style.aspectRatio = `${next.naturalWidth} / ${next.naturalHeight}`;
      if (cam === "top" && (next.naturalWidth !== IMG_W || next.naturalHeight !== IMG_H)) {
        IMG_W = next.naturalWidth; IMG_H = next.naturalHeight; renderOverlay();
      }
      onload && onload(next);
    };
    next.onerror = () => onerror && onerror();
    next.src = src;
  }

  /* ---------- Plan d'action ----------
     Étapes affichées : 3 étapes fixes (comprendre, percevoir, planifier),
     une par PlanAction, puis la vérification finale. */
  function phaseStatus(key) {
    const order = ["understand", "perceive", "plan", "execute", "verify", "done"];
    const cur = order.indexOf(state.phase), me = order.indexOf(key);
    if (cur < 0 || me > cur) return "pending";
    return me === cur ? "running" : "done";
  }

  function renderPlan() {
    const items = [
      { label: "Comprendre la consigne", status: phaseStatus("understand") },
      { label: "Observer la scène", status: phaseStatus("perceive") },
      { label: "Planifier les mouvements", status: phaseStatus("plan") },
    ];
    (state.plan?.actions || []).forEach((a, i) => {
      const p = state.progress[i] || { status: "pending" };
      const dest = a.destination_id ? ` → ${describePlatform(a.destination_id)}` : "";
      items.push({
        label: `${a.destination_id ? "Déplacer" : "Saisir"} ${describeObject(a.object_id)}${dest}`,
        sub: p.status === "running" && p.step ? `${STEP_FR[p.step] || p.step} · ${a.steps.indexOf(p.step) + 1}/${a.steps.length}` : null,
        status: p.status,
      });
    });
    if (!state.plan) items.push({ label: "Exécuter les actions", status: "pending" });
    items.push({ label: "Vérifier le résultat", status: phaseStatus("verify") });

    $("#plan-steps").innerHTML = items.map((it) =>
      `<li class="step" data-status="${it.status}"><span class="step-icon"></span>
        <span class="step-label">${esc(it.label)}${it.sub ? `<span class="step-sub">${esc(it.sub)}</span>` : ""}</span></li>`
    ).join("");

    const done = items.filter((it) => it.status === "done").length;
    const pct = Math.round((done / items.length) * 100);
    $("#plan-progress").style.width = pct + "%";
    $("#plan-progress-label").textContent = pct + " %";
    $("#plan-meta").textContent = state.plan ? `${state.plan.actions.length} action(s)` : "Aucun plan";
  }

  function setPlan(plan) {
    state.plan = plan;
    state.progress = plan.actions.map(() => ({ status: "pending" }));
    renderPlan();
  }
  function setActiveAction(i, step) { state.progress[i] = { status: "running", step }; renderPlan(); }
  function completeAction(i) { state.progress[i] = { status: "done" }; renderPlan(); }
  function failAction(i) { state.progress[i] = { status: "failed" }; renderPlan(); }

  /* ---------- État du système ---------- */
  function renderSystem() {
    $("#system-badges").innerHTML = Object.keys(SYSTEM_LABEL).map((k) => {
      const [label, tone] = SYSTEM_STATES[k][state.system[k]] || [state.system[k], null];
      return `<dt>${SYSTEM_LABEL[k]}</dt><dd><span class="badge"${tone ? ` data-tone="${tone}"` : ""}>${esc(label)}</span></dd>`;
    }).join("");
  }
  function setSystem(patch) { Object.assign(state.system, patch); renderSystem(); }

  function setConnection(id, status) {
    const el = $(`#conn-${id}`);
    el.dataset.status = status;
    el.querySelector("span").textContent = status === "ok" ? "Sandbox connectée" : status === "error" ? "Sandbox injoignable" : "Sandbox inconnue";
  }

  function setJoints(joints) {
    $("#joints").innerHTML = joints.map((j) => {
      const pct = ((j.value - j.min) / (j.max - j.min)) * 100;
      return `<li><span class="name">${j.name}</span><span class="bar"><span style="left:${pct}%"></span></span><span class="meta">${j.value.toFixed(2)}</span></li>`;
    }).join("");
  }

  // MissionResult
  function setResult(r) {
    const el = $("#mission-result");
    const title = { success: "Mission réussie", failure: "Mission échouée", clarification_needed: "Précision demandée" }[r.status];
    el.hidden = false;
    el.dataset.status = r.status;
    el.innerHTML = `<strong>${title} · ${r.attempts} tentative(s)</strong>${esc(r.explanation)}` +
      (r.last_error ? `<br><small>Dernière erreur : ${esc(r.last_error)}</small>` : "") +
      (r.clarification_question ? `<br><em>${esc(r.clarification_question)}</em>` : "");
  }

  function setMission(id) {
    const sc = MOCK.SCENARIOS.find((s) => s.id === id);
    $("#mission-title").textContent = sc ? `Mission ${sc.label}` : "Mission libre";
    $("#scenario-select").value = id;
  }

  function reset() {
    Object.assign(state, { scene: null, plan: null, progress: [], phase: null, highlighted: null });
    $("#chat-log").innerHTML = "";
    $("#cot-log").innerHTML = "";
    $("#mission-result").hidden = true;
    renderOverlay(); renderSceneList(); renderPlan(); renderPhases();
    setSystem({ agent: "idle", vision: "unknown" });
  }

  const ui = {
    addMessage, addThought, setPhase, setScene, highlight, setCamera, setPlan,
    setActiveAction, completeAction, failAction, setSystem, setConnection,
    setJoints, setResult, setMission, reset,
  };
  window.AgentUI = ui;

  /* ---------- Interactions ---------- */
  const select = $("#scenario-select");
  select.innerHTML = `<option value="">Mission libre</option>` +
    MOCK.SCENARIOS.map((s) => `<option value="${s.id}">${esc(s.label)}</option>`).join("");
  select.addEventListener("change", () => {
    setMission(select.value);
    const sc = MOCK.SCENARIOS.find((s) => s.id === select.value);
    $("#chat-text").value = sc ? sc.prompt : "";
    $("#chat-text").focus();
  });

  $("#chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const text = $("#chat-text").value.trim();
    if (!text) return;
    addMessage("user", text);
    $("#chat-text").value = "";
    // TODO : envoyer la consigne au backend agent
    addMessage("system", "Backend agent non branché : consigne non envoyée.");
  });

  $("#mic-btn").addEventListener("click", (e) => {
    // TODO : reconnaissance vocale (bonus) ; ici on bascule seulement l'état visuel
    e.currentTarget.classList.toggle("recording");
  });

  $("#overlay-toggle").addEventListener("change", (e) => {
    document.querySelector('.camera[data-cam="top"] .camera-overlay').hidden = !e.target.checked;
  });

  let timers = [];
  $("#demo-btn").addEventListener("click", () => {
    timers.forEach(clearTimeout);
    timers = MOCK.DEMO(ui).map(([ms, fn]) => setTimeout(fn, ms));
  });

  $("#estop-btn").addEventListener("click", () => {
    timers.forEach(clearTimeout);
    timers = [];
    // TODO : appeler l'arrêt d'urgence du backend (robot.safety.emergency_stop)
    setSystem({ agent: "error", robot: "stopped" });
    addMessage("agent", "Arrêt d'urgence déclenché : toutes les commandes sont coupées.", "error");
    addThought(state.phase || "execute", "Arrêt d'urgence demandé par l'opérateur.", "error");
  });

  // État initial
  reset();
  setJoints(MOCK.JOINTS);
  addMessage("system", "Interface prête. « Rejouer une démo » montre une mission S3 factice.");
})();

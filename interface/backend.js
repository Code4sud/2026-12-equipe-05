// Client HTTP de l'agent. Le journal est lu par index et les interrogations se succèdent.
const CADENCE_MS = 500;
const TIMEOUT_MS = 5000;
// Charger un scénario : chargement côté sandbox (jusqu'à 30 s) puis retour du
// bras au repos (attente du mouvement jusqu'à 60 s), d'où une marge large.
const TIMEOUT_CHARGEMENT_MS = 120000;
// Arrêt : un seul POST /move/stop, mais la sandbox peut mettre jusqu'à 30 s.
const TIMEOUT_ARRET_MS = 35000;
const ECHECS_AVANT_ERREUR = 3;
const PHASES = ["perceive", "understand", "plan", "execute", "verify", "done"];
const ETATS_SYSTEME = {
  agent: ["idle", "thinking", "executing", "waiting_user", "done", "error"],
  robot: ["idle", "moving", "stopped", "error", "unknown"],
  vision: ["ready", "unknown"],
};

export function lireBaseAgent(recherche, adresseLocale) {
  const adresse = new URLSearchParams(recherche).get("agent") || adresseLocale;
  return typeof adresse === "string" ? adresse.trim().replace(/\/+$/, "") : "";
}

export function scenarioValide(id) {
  return typeof id === "string" && id.length === 2 && /^S[1-9]$/.test(id);
}

export function seedValide(seed) {
  return Number.isSafeInteger(seed) && seed >= 0;
}

const STATUTS_RESULTAT = ["success", "failure", "clarification_needed"];

export function filtrerSysteme(systeme) {
  return Object.fromEntries(Object.entries(ETATS_SYSTEME)
    .filter(([cle, valeurs]) => valeurs.includes(systeme?.[cle]))
    .map(([cle]) => [cle, systeme[cle]]));
}

// Les codes d'outil déterminent les événements. Aucun résultat brut ne devient une ligne.
export function convertirToolLog({ index, name, arguments: args, result, error }) {
  const id = `tool_${index}`;
  switch (name) {
    case "robot_step":
      if (Number.isSafeInteger(args?.start)) {
        return [{
          type: "command_result", command_id: `tool_${args.start}`, success: !error, error_message: error,
        }];
      }
      return [{
        type: "command", id, step: args.step,
        tool: args.step === "verify_result" ? "verify_result" : "move_robot",
        args: { cible: args.target },
      }];
    case "move_robot":
    case "control_gripper":
      return [
        {
          type: "command", id,
          tool: name === "move_robot" ? "move_robot" : "move_gripper",
          args: name === "move_robot" ? args ?? {} : { state: args?.state },
        },
        { type: "command_result", command_id: id, success: !error, error_message: error },
      ];
    case "clear_view":
      // Le bras sort de l'image avant une photo (#10) : un vrai mouvement.
      return [
        { type: "command", id, step: "clear_view", tool: "clear_view", args: {} },
        { type: "command_result", command_id: id, success: !error, error_message: error },
      ];
    case "verify_result": {
      const ok = !error && result?.status === "success";
      return [{
        type: "verification", check: "mission_result",
        // En cas d'échec, le vérificateur de #10 dit pourquoi dans last_error.
        ok, error_message: error || (ok ? undefined : result?.last_error),
      }];
    }
    case "ask_clarification":
      return [];
    case "observe_scene":
    case "detect_objects":
      return [{ type: "observation", tool: name }];
    case "appel_llm":
      return [{
        type: "observation", tool: name, fournisseur: args.fournisseur,
        duree_ms: args.duree_ms, tokens: args.tokens?.total_tokens, error,
      }];
    default:
      return [{ type: "observation", tool: "unknown" }];
  }
}

function empreinte(valeur) {
  return JSON.stringify(valeur, (_, element) => {
    if (!element || typeof element !== "object" || Array.isArray(element)) return element;
    return Object.fromEntries(Object.keys(element).sort().map((cle) => [cle, element[cle]]));
  });
}

export function creerBackend(base, ui) {
  let actif = false;
  let minuterie;
  let lecture = null;
  let version = 0;
  let echecs = 0;
  let index = 0;
  let indexMessage = 0;
  let mission = null;
  let envoiConsigne = false;
  let missionAttendue = null;
  let questionAffichee = null;
  let indexQuestion = null;
  let empreintes = {};
  let phaseAffichee = null;

  async function appeler(route, { corps, signal, timeoutMs = TIMEOUT_MS } = {}) {
    if (!base) throw new Error("backend agent non branché");
    const delai = AbortSignal.timeout(timeoutMs);
    let reponse;
    let donnees;
    try {
      reponse = await fetch(`${base}${route}`, {
        cache: "no-store",
        signal: signal ? AbortSignal.any([signal, delai]) : delai,
        ...(corps && {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(corps),
        }),
      });
      donnees = await reponse.json();
    } catch (erreur) {
      if (delai.aborted) throw new Error("délai de réponse dépassé");
      if (!reponse) throw new Error("backend injoignable");
      if (reponse.ok) throw new Error("réponse JSON invalide");
    }
    if (!reponse.ok) {
      const message = typeof donnees?.error === "string" ? donnees.error : `erreur HTTP ${reponse.status}`;
      throw Object.assign(new Error(message), { statut: reponse.status });
    }
    return donnees;
  }

  async function envoyer(route, corps, libelle, messages = {}, timeoutMs = TIMEOUT_MS) {
    try {
      return await appeler(route, { corps, timeoutMs });
    } catch (erreur) {
      ui.addMessage("system", `${libelle} : ${messages[erreur.statut] ?? erreur.message}`, "error");
      return null;
    }
  }

  function actualiserActivite() {
    ui.setActiviteBackend(
      envoiConsigne || missionAttendue !== null || mission?.running === true,
      Boolean(questionAffichee),
      // Chargement lancé ailleurs (autre onglet, page rechargée) : le backend le publie.
      mission?.loading === true,
      // Scénario et seed réellement chargés côté backend : cible du bouton Recharger.
      scenarioValide(mission?.scenario) && seedValide(mission?.seed)
        ? { scenario: mission.scenario, seed: mission.seed } : null,
    );
  }

  async function envoyerConsigne(phrase) {
    if (envoiConsigne) {
      ui.addMessage("system", "Consigne non transmise : un envoi est déjà en cours.", "error");
      return null;
    }
    envoiConsigne = true;
    actualiserActivite();
    const reponse = await envoyer("/ui/mission", { phrase }, "Consigne non transmise", {
      400: "la consigne est vide.",
      409: "une mission est déjà en cours.",
    });
    envoiConsigne = false;
    if (reponse?.id != null && reponse.id !== mission?.id) missionAttendue = reponse.id;
    actualiserActivite();
    return reponse;
  }

  function envoyerReponse(texte) {
    return envoyer("/ui/answer", { text: texte }, "Réponse non transmise", {
      400: "la réponse est vide.",
      409: "aucune question n’est en attente.",
    });
  }

  async function chargerScenario(id, seed) {
    if (!scenarioValide(id) || (seed !== undefined && !seedValide(seed))) {
      ui.addMessage("system", "Choisissez un scénario et une seed entière positive ou nulle.", "error");
      return null;
    }

    const resultat = await envoyer(`/ui/scenario/${id}`, seed === undefined ? {} : { seed }, "Scénario non chargé", {
      409: "une mission ou une demande de précision est en cours.",
      502: "la sandbox n’a pas terminé le chargement.",
    }, TIMEOUT_CHARGEMENT_MS);
    if (!resultat) return null;
    if (resultat.scenario !== id || !seedValide(resultat.seed)) {
      ui.addMessage("system", "Scénario non chargé : réponse du backend invalide.", "error");
      return null;
    }

    // Ignorer toute lecture lancée avant la confirmation du chargement.
    version += 1;
    index = 0;
    indexMessage = 0;
    mission = { id: null, scenario: id, seed: resultat.seed };
    missionAttendue = null;
    reinitialiserMission();
    actualiserActivite();
    ui.addMessage("system", `Scénario ${id} chargé (seed ${resultat.seed}).`);
    return resultat;
  }

  async function arreter() {
    try {
      const reponse = await appeler("/ui/stop", { corps: {}, timeoutMs: TIMEOUT_ARRET_MS });
      if (reponse?.stopped !== true) throw new Error("confirmation absente");
      version += 1;
      ui.addMessage("system", "Arrêt confirmé par le backend.");
      return true;
    } catch (erreur) {
      ui.addMessage("system", `Arrêt NON confirmé par le backend : ${erreur.message}`, "error");
      return false;
    }
  }

  // Les phases n'avancent que dans un sens, sauf l'exécution qui reprend après un échec.
  function afficherPhase(phase, { avancer = true } = {}) {
    if (avancer && PHASES.indexOf(phase) <= PHASES.indexOf(phaseAffichee)) return;
    phaseAffichee = phase;
    ui.setPhase(phase);
  }

  function reinitialiserMission() {
    phaseAffichee = null;
    questionAffichee = null;
    indexQuestion = null;
    empreintes = {};
    ui.resetMission();
  }

  function appliquerSiChange(cle, valeur, appliquer) {
    const nouvelle = empreinte(valeur);
    if (empreintes[cle] === nouvelle) return;
    appliquer(valeur);
    empreintes[cle] = nouvelle;
  }

  function appliquerEtat(etat) {
    if (!etat?.mission || !Array.isArray(etat.journal) || !Number.isSafeInteger(etat.next) || etat.next < 0) {
      throw new Error("état du backend invalide");
    }

    const ancienneMission = mission;
    const nouvelleMission = etat.mission;
    const debutMission = nouvelleMission.id != null && nouvelleMission.id !== mission?.id;
    const scenarioChange = mission && (
      mission.scenario !== nouvelleMission.scenario || mission.seed !== nouvelleMission.seed
    );
    const agentRecree = scenarioChange || (mission?.id != null && nouvelleMission.id == null);
    const relireJournal = etat.next < index || (agentRecree && index > 0);
    const relireMessages = Number.isSafeInteger(etat.messages_next)
      && (etat.messages_next < indexMessage || (agentRecree && indexMessage > 0));
    const resultat = STATUTS_RESULTAT.includes(etat.result?.status) ? etat.result : null;
    const question = resultat?.status === "clarification_needed"
      && typeof resultat.clarification_question === "string" ? resultat.clarification_question : null;
    if (nouvelleMission.id === missionAttendue || debutMission || scenarioChange) missionAttendue = null;
    mission = nouvelleMission;
    ui.setJournalMission?.(base, nouvelleMission.id);

    if (debutMission || scenarioChange || relireJournal) reinitialiserMission();
    if (!ancienneMission && scenarioValide(nouvelleMission.scenario)) {
      ui.initialiserScenario(nouvelleMission.scenario);
    }

    appliquerSiChange("robot", [etat.joints, etat.pose?.z], ([joints, z]) => ui.setJoints(joints ?? [], z));
    appliquerSiChange("scene", etat.scene, ui.setScene);
    appliquerSiChange("plan", etat.plan, ui.setPlan);

    const lignes = relireJournal ? [] : etat.journal
      .filter((ligne) => Number.isSafeInteger(ligne?.index) && ligne.index >= index && ligne.index < etat.next)
      .sort((a, b) => a.index - b.index);
    if (relireMessages) {
      indexMessage = 0;
    } else if (Array.isArray(etat.messages) && Number.isSafeInteger(etat.messages_next)) {
      for (const message of etat.messages) {
        if (message.index >= indexMessage && message.index < etat.messages_next && typeof message.text === "string") {
          ui.addMessage("agent", message.text);
          indexMessage = message.index + 1;
        }
      }
      indexMessage = etat.messages_next;
    }

    const demande = question ? lignes.findLast((ligne) => ligne.name === "ask_clarification") : null;
    const questionRepetee = demande && indexQuestion !== null && demande.index !== indexQuestion;
    if (!relireMessages && (question !== questionAffichee || questionRepetee)) {
      if (question) ui.awaitClarification(question, envoyerReponse);
      else ui.resolveClarification();
      questionAffichee = question;
      delete empreintes.result;
    }
    indexQuestion = question ? (demande?.index ?? indexQuestion) : null;
    actualiserActivite();
    appliquerSiChange("result", resultat, ui.setResult);

    // Les composants peuvent aussi écrire les pastilles. Le backend a le dernier mot.
    ui.setSystem(filtrerSysteme(etat.system));

    // La réponse à l'ancien index peut omettre le début du nouveau journal.
    if (relireJournal) {
      index = 0;
      return;
    }

    // Une mission commence par l'observation de la scène (aussi après une relecture du journal).
    const missionActive = nouvelleMission.running || etat.next > (nouvelleMission.journal_start ?? 0);
    if (nouvelleMission.id != null && missionActive && phaseAffichee === null) afficherPhase("perceive");
    for (const ligne of lignes) {
      if (ligne.index < index) continue;
      convertirToolLog(ligne).forEach(ui.logEvent);
      const missionCourante = ligne.index >= (nouvelleMission.journal_start ?? 0);
      if (missionCourante && ligne.name === "robot_step") {
        const { action, step, phase, start, last } = ligne.arguments;
        if (Number.isSafeInteger(action)) {
          if (start === undefined) {
            if (action === 0 && step === "approach" && phase === "pick") ui.setPlan(etat.plan);
            afficherPhase("execute", { avancer: false });
            ui.setActiveAction(action, step, phase);
          } else if (ligne.error) {
            ui.failAction(action);
          } else if (last) {
            ui.completeAction(action);
          }
        }
      } else if (missionCourante && ligne.name === "verify_result") {
        afficherPhase("verify");
      } else if (missionCourante && !ligne.error && ligne.name === "observe_scene") {
        afficherPhase("understand"); // scène vue : la consigne est lue ensuite
      } else if (missionCourante && !ligne.error && ligne.name === "appel_llm") {
        afficherPhase("plan"); // consigne comprise : le plan est construit au premier mouvement
      }
      index = ligne.index + 1;
    }
    if (resultat?.status === "success") afficherPhase("done");
    index = etat.next;
  }

  async function lireEtat() {
    if (!actif || lecture) return;
    lecture = new AbortController();
    const versionLue = version;
    try {
      const etat = await appeler(`/ui/state?since=${index}&messages_since=${indexMessage}`, { signal: lecture.signal });
      if (versionLue !== version) return;
      appliquerEtat(etat);
      echecs = 0;
      ui.setConnection("backend", "ok");
    } catch {
      if (versionLue === version && ++echecs === ECHECS_AVANT_ERREUR) {
        ui.setConnection("backend", "error");
      }
    } finally {
      lecture = null;
      if (actif) minuterie = setTimeout(lireEtat, CADENCE_MS);
    }
  }

  function start() {
    if (!base || actif) return;
    actif = true;
    echecs = 0;
    ui.setConnection("backend", "unknown");
    lireEtat();
  }

  function stop() {
    actif = false;
    version += 1;
    clearTimeout(minuterie);
    lecture?.abort();
  }

  return {
    base, start, stop, envoyerConsigne, envoyerReponse, chargerScenario, arreter,
  };
}

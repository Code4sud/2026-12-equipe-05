// Client HTTP de l'agent. Le journal est lu par index et les interrogations se succèdent.
const CADENCE_MS = 500;
const TIMEOUT_MS = 5000;
const ECHECS_AVANT_ERREUR = 3;
const ETATS_SYSTEME = {
  agent: ["idle", "thinking", "executing", "waiting_user", "done", "error"],
  robot: ["idle", "moving", "stopped", "error", "unknown"],
  vision: ["ready", "unknown"],
};

export function lireBaseAgent(recherche, adresseLocale) {
  const adresse = new URLSearchParams(recherche).get("agent") || adresseLocale;
  return typeof adresse === "string" ? adresse.trim().replace(/\/+$/, "") : "";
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
    case "verify_result":
      return [{
        type: "verification", check: "mission_result",
        expected: result?.expected, observed: result?.observed,
        ok: !error && result?.status === "success", error_message: error,
      }];
    case "ask_clarification":
      return [];
    case "observe_scene":
    case "detect_objects":
      return [{ type: "observation", tool: name }];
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
  let mission = null;
  let questionAffichee = null;
  let demoAffichee = false;
  let empreintes = {};

  async function appeler(route, { corps, signal } = {}) {
    if (!base) throw new Error("backend agent non branché");
    const delai = AbortSignal.timeout(TIMEOUT_MS);
    let reponse;
    let donnees;
    try {
      reponse = await fetch(`${base}${route}`, {
        cache: "no-store",
        signal: signal ? AbortSignal.any([signal, delai]) : delai,
        ...corps && {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(corps),
        },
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

  function reinitialiserMission() {
    demoAffichee = false;
    questionAffichee = null;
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

    const nouvelleMission = etat.mission;
    const debutMission = nouvelleMission.id != null && nouvelleMission.id !== mission?.id;
    const scenarioChange = mission && (
      mission.scenario !== nouvelleMission.scenario || mission.seed !== nouvelleMission.seed
    );
    const relireJournal = etat.next < index || (scenarioChange && index > 0);
    const resultat = STATUTS_RESULTAT.includes(etat.result?.status) ? etat.result : null;
    const question = resultat?.status === "clarification_needed"
      && typeof resultat.clarification_question === "string" ? resultat.clarification_question : null;
    ui.setActiviteBackend(nouvelleMission.running === true, Boolean(question));

    // Une démo garde la main sur l'affichage jusqu'à une activité réelle.
    if (demoAffichee && !debutMission && !scenarioChange && !nouvelleMission.running && !question && !relireJournal) {
      mission = nouvelleMission;
      return;
    }
    if (debutMission || scenarioChange || demoAffichee || relireJournal) reinitialiserMission();
    mission = nouvelleMission;

    appliquerSiChange("scene", etat.scene, ui.setScene);
    appliquerSiChange("plan", etat.plan, ui.setPlan);

    if (question !== questionAffichee) {
      if (question) ui.awaitClarification(question);
      else ui.resolveClarification();
      questionAffichee = question;
      delete empreintes.result;
    }
    appliquerSiChange("result", resultat, ui.setResult);

    // Les composants peuvent aussi écrire les pastilles. Le backend a le dernier mot.
    ui.setSystem(filtrerSysteme(etat.system));

    // La réponse à l'ancien index peut omettre le début du nouveau journal.
    if (relireJournal) {
      index = 0;
      return;
    }

    const lignes = etat.journal
      .filter((ligne) => Number.isSafeInteger(ligne?.index) && ligne.index >= index && ligne.index < etat.next)
      .sort((a, b) => a.index - b.index);
    for (const ligne of lignes) {
      if (ligne.index < index) continue;
      convertirToolLog(ligne).forEach(ui.logEvent);
      index = ligne.index + 1;
    }
    index = etat.next;
  }

  async function lireEtat() {
    if (!actif || lecture) return;
    lecture = new AbortController();
    const versionLue = version;
    try {
      const etat = await appeler(`/ui/state?since=${index}`, { signal: lecture.signal });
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
    base, start, stop,
    afficherDemo() { demoAffichee = true; },
  };
}

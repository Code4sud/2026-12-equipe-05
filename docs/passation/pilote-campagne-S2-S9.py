# Copie de référence du pilote de la campagne S2-S9 (logs/banc/<dossier>/pilote.py).
# Ses chemins supposent cet emplacement : le copier dans un dossier de logs/banc/ avant de le lancer.
"""Pilote temporaire de la campagne S2-S9 : une seule mission par seed, jamais rejouée."""
import json
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path
from uuid import uuid4

RACINE = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(RACINE))

import requests  # noqa: E402

import scripts.banc as banc  # noqa: E402
from agent.journal_mission import JournalMission, JournauxMissions  # noqa: E402
from agent.models import MissionResult  # noqa: E402
from agent.perception import CameraSceneObserver  # noqa: E402
from robot.robot_api import SandboxError  # noqa: E402
from scripts.essais import (  # noqa: E402
    ClientEssai, charger, debloquer, dossier_essai, ecrire_json, exclusivite,
)

CAMPAGNE = Path(__file__).resolve().parent
ETAT = CAMPAGNE / "etat.json"
ORDRE = ["S5", "S6", "S9", "S2", "S3", "S4", "S7", "S8"]
SEEDS = [1, 2, 3]
CONSIGNE_S8 = "Range tous les cubes sur les plateaux de même couleur, puis vérifie le résultat."
REPONSE_S9 = "Range tous les cubes sur les plateaux de même couleur."

DERNIER = {}


class AgentCapture(banc.AgentBanc):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        DERNIER["agent"] = self


banc.AgentBanc = AgentCapture  # _tentative construit son agent par ce nom


class ClientGarde(ClientEssai):
    """Refuse tout POST /move/* tant que la garde est levée (premier tour de S9)."""

    garde = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.mouvements_refuses = []

    def _request(self, method, path, **kwargs):
        if self.garde and method == "POST" and path.startswith("/move/"):
            self.mouvements_refuses.append({"path": path, "at": datetime.now().isoformat()})
            raise SandboxError("Mouvement interdit avant la clarification.")
        return super()._request(method, path, **kwargs)


def log(*args):
    print(f"[{datetime.now():%H:%M:%S}]", *args, flush=True)


def lire_etat():
    return json.loads(ETAT.read_text(encoding="utf-8")) if ETAT.exists() else {}


def ecrire_etat(etat):
    tmp = ETAT.with_suffix(".tmp")
    tmp.write_text(json.dumps(etat, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(ETAT)


def demo_libre():
    try:
        d = requests.get("http://127.0.0.1:8791/ui/state", timeout=5).json()
    except Exception as exc:  # inaccessible : on ne pilote pas à l'aveugle
        return False, f"démo inaccessible : {exc}"
    m = d["mission"]
    res = d.get("result") or {}
    if m["running"] is not False or m.get("loading"):
        return False, "mission de démo active"
    if res.get("status") == "clarification_needed":
        return False, "question utilisateur en attente dans la démo"
    return True, "libre"


def attendre_demo(limite_s=1800):
    fin = time.monotonic() + limite_s
    while True:
        ok, raison = demo_libre()
        if ok:
            return
        if time.monotonic() > fin:
            raise RuntimeError(f"Démo indisponible depuis {limite_s} s : {raison}")
        log("attente :", raison)
        time.sleep(15)


def dump(obj):
    if obj is None:
        return None
    return obj.model_dump(mode="json") if hasattr(obj, "model_dump") else obj


def observer_fin(api):
    try:
        return CameraSceneObserver(api).observe().model_dump(mode="json")
    except Exception as exc:
        return {"erreur": str(exc)}


def contexte_agent(agent):
    if agent is None:
        return {}
    return {
        "instruction": dump(getattr(agent, "instruction", None)),
        "scene_initiale": dump(agent.scene_before) or dump(agent.scene),
        "plan_execute": dump(agent.executed_plan),
        "tentatives_agent": agent.attempts,
        "journal_outils": agent.journal_dicts(),
    }


def essai_banc(api, scenario, seed):
    consigne = CONSIGNE_S8 if scenario == "S8" else banc.CONSIGNES[scenario]
    saisie = scenario in ("S5", "S6")
    DERNIER.clear()
    rapport = banc._tentative(api, scenario, seed, consigne, saisie_seule=saisie, sans_llm=True)
    return rapport, DERNIER.get("agent")


def essai_s9(api, seed):
    dossier = dossier_essai(f"S9_seed{seed}")
    agent = banc.AgentBanc(api, dossier, saisie_seule=False, sans_llm=True)
    journaux = JournauxMissions()
    consigne = banc.CONSIGNES["S9"]
    rapport = dict(scenario="S9", seed=seed, consigne=consigne, reponse=REPONSE_S9, saisie_seule=False,
                   dossier=str(dossier), etapes=agent.etapes, captures=agent.captures)
    debut = time.monotonic()
    charger(api, "S9", seed)
    rapport["chargement_s"] = round(time.monotonic() - debut, 3)
    agent.photo("initiale")

    # Tour 1 : aucune commande de mouvement autorisée.
    agent.consigne, agent.reponse = consigne, False
    if journaux.dossier:
        agent.trace = JournalMission(journaux, journaux.dossier, uuid4().hex, "S9", seed, consigne, None)
        rapport["journal_tour1"] = str(agent.trace.chemin)
        agent.trace.ligne("debut", **agent.trace.entete)
    api.garde = True
    t1 = time.monotonic()
    try:
        r1 = agent.process_instruction(consigne)
    except Exception as exc:
        r1 = MissionResult(status="failure", attempts=agent.attempts, last_error=str(exc), explanation=str(exc))
    finally:
        api.garde = False
    rapport["tour1_s"] = round(time.monotonic() - t1, 3)
    if agent.trace:
        agent.trace.terminer(r1, agent.fournisseur)
    scene_initiale = dump(agent.scene)
    rapport["tour1"] = dump(r1)
    rapport["mouvements_refuses_tour1"] = list(api.mouvements_refuses)
    journal_tour1 = agent.journal_dicts()
    ok1 = r1.status == "clarification_needed" and not api.mouvements_refuses and bool(r1.clarification_question)
    rapport["tour1_conforme"] = ok1

    r2 = None
    if ok1:
        # Tour 2 : même agent, même mémoire, scène et plan invalidés comme dans ui_server.
        agent.reponse = True
        agent.fournisseur = None
        agent.scene = agent.plan = agent.plan_id = None
        agent.scene_before = agent.executed_plan = None
        agent._plans.clear()
        agent.result = None
        agent.attempts = 0
        if journaux.dossier:
            agent.trace = JournalMission(journaux, journaux.dossier, uuid4().hex, "S9", seed, consigne, REPONSE_S9)
            rapport["journal_tour2"] = str(agent.trace.chemin)
            agent.trace.ligne("debut", **agent.trace.entete)
        t2 = time.monotonic()
        try:
            r2 = agent.process_instruction(REPONSE_S9)
        except Exception as exc:
            r2 = MissionResult(status="failure", attempts=agent.attempts, last_error=str(exc), explanation=str(exc))
        rapport["duree_s"] = round(time.monotonic() - t2, 3)
        if agent.trace:
            agent.trace.terminer(r2, agent.fournisseur)
        rapport["tour2"] = dump(r2)
    else:
        rapport["duree_s"] = None
    agent.photo("fin")
    final = r2 or r1
    rapport.update(statut=final.status, cause=final.last_error or final.clarification_question,
                   explication=final.explanation, fournisseur=agent.fournisseur)
    ecrire_json(dossier / "rapport.json", rapport)
    ctx = contexte_agent(agent)
    ctx["scene_initiale"] = scene_initiale
    ctx["journal_tour1"] = journal_tour1
    return rapport, ctx


def balles_immobiles(initiale, finale, tol=0.02):
    if not initiale or not finale or "objects" not in (finale or {}):
        return None
    avant = [o for o in initiale["objects"] if o["type"] == "ball"]
    apres = [o for o in finale["objects"] if o["type"] == "ball"]
    lignes = []
    for b in avant:
        candidats = [a for a in apres if a["color"] == b["color"]]
        if not candidats:
            lignes.append({"id": b["id"], "deplacement_m": None, "note": "non revue"})
            continue
        p = b["position"]
        d = min(((a["position"]["x"] - p["x"]) ** 2 + (a["position"]["y"] - p["y"]) ** 2) ** 0.5 for a in candidats)
        lignes.append({"id": b["id"], "deplacement_m": round(d, 4), "immobile": d <= tol})
    return lignes


def main():
    etat = lire_etat()
    for cle, v in etat.items():
        if v.get("statut") == "en_cours":
            v["statut"] = "interrompu_non_rejoue"
            v["note"] = "Essai lancé puis session interrompue : seed non rejouée."
    ecrire_etat(etat)
    arret = None
    api = None
    for scenario in ORDRE:
        for seed in SEEDS:
            cle = f"{scenario}-{seed}"
            if cle in etat:
                log(cle, "déjà lancé, ignoré :", etat[cle]["statut"])
                continue
            if arret:
                etat[cle] = {"statut": "non_execute", "raison": arret}
                ecrire_etat(etat)
                continue
            try:
                attendre_demo()
            except RuntimeError as exc:
                arret = str(exc)
                etat[cle] = {"statut": "non_execute", "raison": arret}
                ecrire_etat(etat)
                continue
            etat[cle] = {"statut": "en_cours", "debut": datetime.now().isoformat()}
            ecrire_etat(etat)
            log("=== début", cle)
            enregistrement = {"scenario": scenario, "seed": seed, "debut": etat[cle]["debut"], "mode": "sans_llm (règles locales)"}
            ctx = {}
            DERNIER.clear()
            try:
                with exclusivite():
                    api = ClientGarde(http_timeout=90)
                    try:
                        if scenario == "S9":
                            rapport, ctx = essai_s9(api, seed)
                        else:
                            rapport, agent = essai_banc(api, scenario, seed)
                            ctx = contexte_agent(agent)
                        enregistrement["rapport"] = rapport
                    except Exception as exc:
                        enregistrement["exception"] = f"{type(exc).__name__}: {exc}"
                        enregistrement["trace"] = traceback.format_exc()
                        agent = DERNIER.get("agent")
                        ctx = ctx or contexte_agent(agent)
                    enregistrement["scene_finale_observee"] = observer_fin(api)
                    if scenario == "S9":
                        enregistrement["balles"] = balles_immobiles(ctx.get("scene_initiale"), enregistrement["scene_finale_observee"])
                    if api.bloque:
                        enregistrement["blocage"] = api.cause_blocage
                        log("blocage :", api.cause_blocage)
                        try:
                            debloquer(api, scenario, seed)  # sécurité uniquement, mission non rejouée
                            enregistrement["deblocage"] = "reset + rechargement réussis"
                        except Exception as exc:
                            enregistrement["deblocage"] = f"échec : {exc}"
                            try:
                                api.stop()
                            except Exception:
                                pass
                            arret = f"Récupération impossible après {cle} : {exc}"
            except Exception as exc:  # verrou, démo occupée au moment de l'entrée...
                enregistrement["exception_hors_essai"] = f"{type(exc).__name__}: {exc}"
                enregistrement["trace"] = traceback.format_exc()
            enregistrement.update(ctx)
            enregistrement["fin"] = datetime.now().isoformat()
            ecrire_json(CAMPAGNE / f"essai_{scenario}_seed{seed}.json", enregistrement)
            r = enregistrement.get("rapport") or {}
            statut = r.get("statut") or ("exception" if "exception" in enregistrement or "exception_hors_essai" in enregistrement else "inconnu")
            etat[cle] = {"statut": statut, "debut": enregistrement["debut"], "fin": enregistrement["fin"],
                         "cause": r.get("cause") or enregistrement.get("exception") or enregistrement.get("exception_hors_essai"),
                         "blocage": enregistrement.get("blocage"), "dossier": r.get("dossier")}
            ecrire_etat(etat)
            log("=== fin", cle, statut, r.get("duree_s"), "s")
    log("campagne terminée")


if __name__ == "__main__":
    main()

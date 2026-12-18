"""Essais de mission sans interface, avec le même agent que la démo."""
import argparse
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from statistics import mean
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.agent import AgentError
from agent.journal_mission import JournalMission, JournauxMissions
from agent.llm import modeles_configures
from agent.models import Instruction, MissionResult, ObjectSelector, Plan
from agent.perception import CameraSceneObserver
from agent.planner import _pick_action, misplaced_objects, validate_plan
from agent.scenarios import PHRASES
from agent.ui_server import _AgentInterface, _RobotMission
from config.settings import SCENARIO_IDS
from scripts.essais import (
    ClientEssai, analyser, charger, debloquer, dossier_essai, ecrire_json, exclusivite, photos,
)
from verification import GraspChecker, SceneVerifier

CONSIGNES = {
    **PHRASES,
    "S3": "Range tous les cubes sur les plateaux de même couleur.",
    "S4": "Mets les grands cubes sur le plateau rouge et les petits sur le bleu.",
    "S5": "Prends le cube bleu situé le plus près du cube jaune.",
    "S6": "Prends le troisième cube bleu à gauche du dernier jaune.",
    "S7": "Range les petits cubes par couleur, sauf le bleu le plus à droite qui va sur le plateau jaune.",
    "S8": "Range la scène selon les règles annoncées, puis vérifie le résultat.",
    "S9": "Exécute le rangement ; si la consigne est ambiguë, demande une précision avant d'agir.",
}


class AgentBanc(_AgentInterface):
    def __init__(self, api, dossier, saisie_seule, sans_llm):
        robot = _RobotMission(lambda: api)
        camera = CameraSceneObserver(api)
        super().__init__(robot, camera, SceneVerifier(robot, view_clear=not saisie_seule),
                         GraspChecker(robot, camera), (lambda: []) if sans_llm else modeles_configures)
        self.dossier = dossier
        self.saisie_seule = saisie_seule
        self.etapes = []
        self.captures = []
        self.cube = None
        self.cible = None
        if saisie_seule:
            self.max_attempts = 1

    def _journaliser_reponse(self, fournisseur, essai, texte):
        """Le banc ne conserve aucune réponse brute de fournisseur."""

    def _journaliser_llm(self, details, erreur):
        # L'erreur de décodage peut contenir un extrait de réponse brute.
        super()._journaliser_llm(details, "Échec de traduction" if erreur else None)

    def _read_consigne(self, phrase):
        instruction = super()._read_consigne(phrase)
        if self.saisie_seule and not instruction.clarification_needed:
            if instruction.action == "move_object":
                self.instruction = Instruction(action="pick_object", object=instruction.object)
            elif instruction.action == "sort_objects":
                # Même ordre et mêmes exceptions que pour le tri, sans dépôt.
                choix = misplaced_objects(instruction, self.scene)
                if not choix:
                    raise ValueError("Aucun cube à saisir dans ce tri.")
                objet, _ = choix[0]
                self.plan = validate_plan(Plan(actions=[_pick_action(objet)]), self.scene)
                self.instruction = Instruction(action="pick_object", object=ObjectSelector(
                    type=objet.type, color=objet.color, size=objet.size))
        return self.instruction

    def _resolve_plan(self, plan_id=None):
        if self.saisie_seule and self.plan is not None:
            return validate_plan(self.plan, self._require_scene())
        return super()._resolve_plan(plan_id)

    def _verify_result(self):
        if self.saisie_seule:
            # La photo de contrôle se prend sur place, même si le bras masque la table.
            self._arm_in_view = False
        return super()._verify_result()

    def call_tool(self, name, arguments=None):
        # Le bras qui masque le cube après une panne ne doit pas provoquer
        # une nouvelle planification sur une scène devenue inexploitable.
        try:
            return super().call_tool(name, arguments)
        except AgentError:
            if self.robot.api.bloque:
                raise RuntimeError(self.robot.api.cause_blocage) from None
            raise

    def photo(self, nom):
        prefixe = f"{len(self.captures) + 1:02d}_{nom}"
        capture = photos(self.robot.api, self.dossier, prefixe)
        self.captures.append(capture)
        if self.cube is not None:
            capture["cube"] = self.cube.model_dump()
            capture["cible"] = self.cible.model_dump()
            analyser(self.dossier, capture, self.cube, self.cible)
        ecrire_json(self.dossier / "captures.json", self.captures)

    @contextmanager
    def _suivre_etape(self, trace, *, action=None, phase=None, derniere=False):
        etape = trace["action"]
        debut = time.monotonic()
        try:
            with super()._suivre_etape(trace, action=action, phase=phase, derniere=derniere):
                yield
        finally:
            duree = round(time.monotonic() - debut, 3)
            self.etapes.append({"phase": phase, "etape": etape, "duree_s": duree})
            print(f"  {phase or 'bras'} / {etape}  {duree:g} s", flush=True)
        if phase == "pick":
            self._photo_etape(etape, action)

    def _photo_etape(self, etape, action):
        cible = self.executed_plan.actions[action]
        self.cube = next(o for o in self.scene_before.objects if o.id == cible.object_id)
        self.cible = next(w.position for w in cible.waypoints if w.label == "saisie")
        precedente = self.etapes[-2]["etape"] if len(self.etapes) > 1 else None
        if etape == "open" and precedente == "approach":
            self.photo("approche")
        elif etape == "approach" and precedente == "open":
            self.photo("reprise")
        elif etape in ("close", "lift"):
            self.photo("fermeture" if etape == "close" else "levee")


def texte_rapport(rapport):
    lignes = [
        f"{rapport['scenario']} seed {rapport['seed']} · {rapport['statut']} · {rapport['duree_s']} s hors chargement",
        rapport["explication"],
        rapport.get("cause") or "",
    ]
    if "interruption" in rapport:
        incident = rapport["interruption"]
        lignes.append(f"Reprise après {incident['cause']} Voir {incident['dossier']}")
    for etape in rapport["etapes"]:
        lignes.append(f"{etape['phase'] or 'bras'} / {etape['etape']}  {etape['duree_s']} s")
    for photo in rapport["captures"]:
        if photo["nom"].endswith(("_approche", "_reprise")):
            mesure = photo.get("dessus")
            ecart = (f"{mesure['ecart_px']} px, {mesure['ecart_mm']} mm" if mesure else "indisponible")
            lignes.append(f"{photo['nom']} · écart pince-cube {ecart}")
    return "\n".join(filter(None, lignes)) + "\n"


def essai(api, scenario, seed, consigne, saisie_seule, sans_llm):
    rapport = _tentative(api, scenario, seed, consigne, saisie_seule, sans_llm)
    if api.bloque:
        debut = time.monotonic()
        debloquer(api, scenario, seed)
        if rapport["statut"] == "failure":
            incident = {cle: rapport[cle] for cle in ("cause", "dossier", "duree_s")}
            incident["reinitialisation_s"] = round(time.monotonic() - debut, 3)
            rapport = _tentative(api, scenario, seed, consigne, saisie_seule, sans_llm, incident)
            if api.bloque:
                debloquer(api, scenario, seed)
    return rapport


def _tentative(api, scenario, seed, consigne, saisie_seule, sans_llm, incident=None):
    dossier = dossier_essai(f"{scenario}_seed{seed}")
    agent = AgentBanc(api, dossier, saisie_seule, sans_llm)
    journaux = JournauxMissions()
    rapport = dict(scenario=scenario, seed=seed, consigne=consigne, saisie_seule=saisie_seule,
                   dossier=str(dossier), etapes=agent.etapes, captures=agent.captures)
    debut = time.monotonic()
    depart = None
    try:
        if incident is None:
            charger(api, scenario, seed)
            rapport["chargement_s"] = round(time.monotonic() - debut, 3)
        else:
            rapport["interruption"] = incident  # scène déjà rechargée par debloquer
        if journaux.dossier:
            agent.trace = JournalMission(journaux, journaux.dossier, uuid4().hex, scenario, seed, consigne, None)
            rapport["journal"] = str(agent.trace.chemin)
            agent.trace.ligne("debut", **agent.trace.entete, saisie_seule=saisie_seule)
        depart = time.monotonic()
        resultat = agent.process_instruction(consigne)
    except Exception as exc:
        raison = str(exc) or type(exc).__name__
        resultat = MissionResult(status="failure", attempts=agent.attempts, last_error=raison, explanation=raison)
    rapport["duree_s"] = round(time.monotonic() - depart, 3) if depart is not None else None
    if agent.trace:
        agent.trace.terminer(resultat, agent.fournisseur)
    agent.photo("fin")
    rapport.update(statut=resultat.status, cause=resultat.last_error or resultat.clarification_question,
                   explication=resultat.explanation, fournisseur=agent.fournisseur)
    ecrire_json(dossier / "rapport.json", rapport)
    resume = texte_rapport(rapport)
    (dossier / "rapport.txt").write_text(resume, encoding="utf-8")
    print(resume, flush=True)
    return rapport


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=SCENARIO_IDS, required=True)
    parser.add_argument("--seeds", nargs="+", type=int, required=True)
    parser.add_argument("--consigne")
    parser.add_argument("--sans-llm", action="store_true")
    parser.add_argument("--saisie-seule", action="store_true")
    args = parser.parse_args()
    with exclusivite():
        api = ClientEssai(http_timeout=90)
        rapports = [essai(api, args.scenario, seed, args.consigne or CONSIGNES[args.scenario],
                           args.saisie_seule, args.sans_llm) for seed in args.seeds]
    succes = sum(r["statut"] == "success" for r in rapports)
    durees = [r["duree_s"] for r in rapports if r["duree_s"] is not None]
    moyenne = round(mean(durees), 3) if durees else None
    bilan = dict(reussites=succes, total=len(rapports), moyenne_s=moyenne, essais=rapports)
    chemin = Path(rapports[0]["dossier"]) / "bilan.json"
    ecrire_json(chemin, bilan)
    resume = f"{succes}/{len(rapports)} réussites, moyenne hors chargement {moyenne} s"
    chemin.with_suffix(".txt").write_text(
        resume + "\n\n" + "\n".join(map(texte_rapport, rapports)), encoding="utf-8")
    print(f"{resume} · {chemin}")
    return int(succes != len(rapports))


if __name__ == "__main__":
    sys.exit(main())

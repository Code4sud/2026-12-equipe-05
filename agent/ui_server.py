"""Backend HTTP de l'interface de démo du bras SO-101F.

Lancement depuis la racine du dépôt avec ``python -m agent.ui_server``.
``UI_HOST`` vaut 127.0.0.1 et ``UI_PORT`` vaut 8791 par défaut.
``UI_ALLOWED_ORIGINS`` remplace les origines CORS (séparées par des virgules).
``SCENE_FILE`` fournit une scène JSON à la place des caméras.
``LLM_PROVIDERS`` règle l’ordre des traducteurs JSON. Par défaut : Oreus, Gemini,
puis les règles locales.

GET /ui/state?since=n&messages_since=m lit l'état, le journal et les
messages du chat à partir des deux curseurs. Un chargement de scénario
recrée l'agent et réinitialise les deux flux.
POST /ui/scenario/{id} charge une scène, POST /ui/mission et /ui/answer
lancent une mission en arrière-plan, POST /ui/stop demande l'arrêt.
GET /ui/depth renvoie tel quel le PNG 16 bits de la profondeur, avec CORS :
la sandbox n'envoie pas cet en-tête, et la page doit lire les octets pour
garder les millimètres. Un client à part le récupère, si bien que la
profondeur reste visible pendant une mission et après un arrêt d'urgence.

L'agent est ``idle`` sans résultat, ``thinking`` pendant une mission et
``executing`` pendant une commande de mouvement. Le résultat final donne
``waiting_user``, ``done`` ou ``error``. Le robot est ``idle`` hors mouvement
et ``moving`` pendant une commande. Un échec de commande donne ``error``.
Un arrêt confirmé donne ``stopped`` jusqu'au prochain chargement réussi.
La vision est ``ready`` dès qu'une scène existe (la dernière observée pendant
un mouvement), ``unknown`` sinon.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import random
import threading
import time
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from agent.agent import Agent, AgentError, ToolLog
from agent.journal_mission import JournalMission, JournauxMissions
from agent.llm import FallbackModel, TextModel, comprendre, modeles_configures
from agent.mcp_server import FileSceneObserver
from agent.messages_mission import Commentaire, conclusion, observation
from agent.models import Instruction, MissionResult, Plan, Scene
from agent.nlp_parser import InstructionParseError, decrire_instruction, detect_ambiguity, parse_french
from agent.perception import AlwaysSuccessVerifier, ResultVerifier, SceneObserver
from config.settings import GRIPPER_LIMIT, JOINT_LIMITS, RECONNECT_TIMEOUT, SAFE_POSE, SCENARIO_IDS
from robot.robot_api import SandboxClient, SandboxError
from verification import GraspChecker, SceneVerifier
from vision import calibration, vision

_ORIGINES = ("http://127.0.0.1:8765", "http://localhost:8765", "https://code4sud.github.io")
_MESSAGE_ARRET = "Mission interrompue par l'arrêt d'urgence."


class _ObservateurCamera:
    """Observation provisoire, remplacée par CameraSceneObserver après la PR #28."""

    def __init__(self, api: SandboxClient):
        self.api = api

    def observe(self) -> Scene:
        rgb = vision.decode_rgb(self.api.get_image("top_rgb"))
        profondeur = vision.decode_depth(self.api.get_image("top_depth"))
        try:
            parametrage = calibration.load_calibration()
        except Exception:
            parametrage = None
        scene, _, _ = vision.observe(rgb, profondeur, parametrage)
        return scene


def _creer_observateur(api: SandboxClient) -> SceneObserver:
    chemin = os.environ.get("SCENE_FILE", "").strip()
    return FileSceneObserver(chemin) if chemin else _ObservateurCamera(api)


def _scene_figee() -> bool:
    """Avec SCENE_FILE, la scène ne change jamais : la comparer à elle-même n'a pas de sens."""
    return bool(os.environ.get("SCENE_FILE", "").strip())


def _creer_verificateur(api: Any) -> ResultVerifier:
    """Verdict de #10 sur une nouvelle photo, comparée à celle d'avant le mouvement."""
    if _scene_figee():
        return AlwaysSuccessVerifier("Mouvement exécuté. Scène figée (SCENE_FILE) : pas de vérification visuelle.")
    return SceneVerifier(api)


def _creer_controle_prise(api: Any, observer: SceneObserver) -> Callable[..., Any] | None:
    """Contrôle de la prise entre la saisie et le dépôt (#10). ``None`` : pas de contrôle."""
    if _scene_figee():
        return None
    return GraspChecker(api, observer)


class _MissionInterrompue(RuntimeError):
    """L'arrêt interdit d'envoyer la commande suivante."""


class _ClientMission(SandboxClient):
    """Vérifie aussi l'arrêt entre le contrôle de disponibilité et le POST de mouvement."""

    def __init__(self, verifier_arret: Callable[[], None]):
        super().__init__()
        self._verifier_arret = verifier_arret
        self.rearmer()

    def rearmer(self) -> None:
        """Nouvelle mission : une panne précédente ne compte plus."""
        self.reconnect_timeout = RECONNECT_TIMEOUT
        self._sim_time = None

    def _before_retry(self) -> None:
        self._verifier_arret()

    def _request(self, method: str, path: str, **kwargs: Any):
        self._verifier_arret()
        return super()._request(method, path, **kwargs)


class _RobotMission:
    """Suit les commandes en cours et vérifie l'arrêt entre deux mouvements."""

    def __init__(self, api_factory: Callable[[], SandboxClient]):
        self.arret = threading.Event()
        self.api = (
            _ClientMission(self.verifier_arret) if api_factory is SandboxClient else api_factory()
        )
        self.en_mouvement = False
        self.erreur_mouvement = False

    def verifier_arret(self) -> None:
        if self.arret.is_set():
            raise _MissionInterrompue(_MESSAGE_ARRET)

    def _mouvement(self, commande, *args, **kwargs):
        self.verifier_arret()
        self.en_mouvement = True
        self.erreur_mouvement = False
        try:
            resultat = commande(*args, **kwargs)
        except Exception:
            self.erreur_mouvement = True
            self.verifier_arret()
            raise
        finally:
            self.en_mouvement = False
        self.verifier_arret()
        return resultat

    def move_pose(self, *args, **kwargs):
        return self._mouvement(self.api.move_pose, *args, **kwargs)

    def move_gripper(self, *args, **kwargs):
        return self._mouvement(self.api.move_gripper, *args, **kwargs)

    def move_joints(self, *args, **kwargs):
        return self._mouvement(self.api.move_joints, *args, **kwargs)

    def stop(self):
        # Arrêt automatique du contrôleur en cas d'échec d'un mouvement.
        self.verifier_arret()
        return self.api.stop()

    def get_image(self, vue: str) -> bytes:
        # Caméra pince lue par la vérification de #10 : aucun mouvement.
        return self.api.get_image(vue)

    # Lectures seules utilisées par le contrôleur pour éviter des gestes inutiles.
    def gripper_angle(self) -> float:
        return self.api.gripper_angle()

    def get_state(self) -> dict:
        return self.api.get_state()


class _AgentInterface(Agent):
    """Relie la réponse HTTP à la précision gardée en mémoire par l'agent."""

    def __init__(
        self,
        robot: _RobotMission,
        observer: SceneObserver,
        verifier: ResultVerifier,
        grasp_check: Callable[..., Any] | None,
        modeles_factory: Callable[[], list[tuple[str, TextModel]]],
    ):
        super().__init__(api=robot, observer=observer, verifier=verifier, grasp_check=grasp_check)
        self.robot = robot
        self.reponse = False
        self.consigne = ""
        self.modeles_factory = modeles_factory
        self.fournisseur: str | None = None
        self.debut_conversation = 0
        self.trace: JournalMission | None = None
        self.commentaire: Commentaire | None = None

    def _reset_mission(self) -> None:
        super()._reset_mission()
        self.commentaire = None

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        self.robot.verifier_arret()
        return super().call_tool(name, arguments)

    def _log(self, name: str, arguments: dict[str, Any], result: Any = None, error: str | None = None) -> ToolLog:
        entree = super()._log(name, arguments, result, error)
        if self.trace is not None:
            self.trace.outil(entree)
        if name == "robot_step" and self.commentaire and not self.robot.arret.is_set():
            self._publier_message(self.commentaire.etape(arguments, error))
        return entree

    def _publier_plan_execute(self, plan: Plan) -> None:
        self.commentaire = Commentaire(
            plan, self.scene_before, self.instruction.action == "sort_objects", self.progress
        )
        if self.trace is not None:
            self.trace.ligne("plan", tentative=self.attempts, plan=plan.model_dump(mode="json"))

    def _journaliser_reponse(self, fournisseur: str, essai: int, texte: str) -> None:
        if self.trace is not None:
            self.trace.ligne("reponse_llm", fournisseur=fournisseur, essai=essai, texte=texte)

    def _journaliser_llm(self, details: dict, erreur: str | None) -> None:
        self._log("appel_llm", details, result="JSON validé" if erreur is None else None, error=erreur)

    def _read_consigne(self, phrase: str) -> Instruction:
        scene = self._require_scene()
        if not self.reponse and not scene.platforms:
            self._publier_message(observation(scene, saisie=False))
        attente = self.memory.pending if self.reponse else None
        # Une précision courte sur un objectif connu passe par la mémoire.
        if attente is not None and attente.object is not None:
            instruction = self.memory.resolve(phrase, scene)
            return self._publier_comprehension(instruction, "local")

        if not self.reponse:
            self.debut_conversation = len(self.memory.turns)
            self.memory.pending = None
        contexte = [
            {"role": "user" if tour.role == "user" else "assistant", "content": tour.text}
            for tour in self.memory.turns[self.debut_conversation:]
        ]
        self.memory.add_user(phrase)
        modeles = FallbackModel(
            self.modeles_factory(), self._journaliser_llm, self.robot.verifier_arret,
            self._journaliser_reponse,
        )
        traduction = comprendre(phrase, scene, modeles, contexte)
        self.robot.verifier_arret()
        if traduction is not None:
            comprehension, fournisseur = traduction
            instruction = comprehension.instruction or Instruction(
                action="move_object", clarification_needed=comprehension.question
            )
            return self._publier_comprehension(
                detect_ambiguity(instruction, scene), fournisseur, comprehension.pourquoi
            )

        try:
            instruction = parse_french(phrase)
        except InstructionParseError as exc:
            if attente is None:
                raise AgentError(f"consigne incomprise : {exc}") from exc
            instruction = attente
        return self._publier_comprehension(
            detect_ambiguity(instruction, scene), "local", "La consigne est interprétée par les règles locales."
        )

    def _publier_comprehension(
        self, instruction: Instruction, fournisseur: str, pourquoi: str | None = None,
    ) -> Instruction:
        self.instruction = instruction
        self.memory.remember(instruction)
        self.fournisseur = fournisseur
        origine = {"oreus": "Oreus", "gemini": "Gemini", "local": "Règles locales"}.get(fournisseur, fournisseur)
        objectif = decrire_instruction(instruction)
        texte = f"{origine} · {objectif}" if objectif else f"{origine} · Précision nécessaire."
        if pourquoi:
            texte += f" {pourquoi}"
        # Attendre l’objectif pour omettre les plateaux lors d’une saisie seule.
        if not self.reponse and self.scene.platforms:
            self._publier_message(observation(self.scene, instruction.action == "pick_object"))
        self._publier_message(texte)
        if self.trace is not None:
            self.trace.ligne(
                "comprehension", fournisseur=fournisseur, objectif=instruction.model_dump(mode="json"),
                justification=pourquoi,
            )
        return instruction

    def _publier_message(self, texte: str | None) -> None:
        if not texte:
            return
        message = {"index": len(self.messages), "text": texte}
        self.messages.append(message)
        if self.trace is not None:
            self.trace.ligne("message", message=message)


async def _lire_corps(requete: Request) -> dict[str, Any]:
    brut = await requete.body()
    if not brut.strip():
        return {}
    try:
        corps = json.loads(brut)
    except ValueError as exc:
        raise HTTPException(400, "Le corps de la requête doit être un objet JSON.") from exc
    if not isinstance(corps, dict):
        raise HTTPException(400, "Le corps de la requête doit être un objet JSON.")
    return corps


async def _erreur_http(requete: Request, erreur: HTTPException) -> JSONResponse:
    messages = {404: "Route inconnue.", 405: "Méthode non autorisée."}
    return JSONResponse(
        {"error": messages.get(erreur.status_code, erreur.detail)},
        status_code=erreur.status_code,
        headers=erreur.headers,
    )


async def _erreur_interne(requete: Request, erreur: Exception) -> JSONResponse:
    return JSONResponse({"error": "Erreur interne du serveur."}, status_code=500)


class _CorsJSON(CORSMiddleware):
    """Conserve les décisions CORS de Starlette avec un corps JSON."""

    def preflight_response(self, request_headers: Headers) -> JSONResponse:
        reponse = super().preflight_response(request_headers)
        corps = {} if reponse.status_code == 200 else {"error": "Requête CORS non autorisée."}
        entetes = dict(reponse.headers)
        del entetes["content-length"]
        del entetes["content-type"]
        return JSONResponse(corps, reponse.status_code, headers=entetes)


class _Interface:
    """La boucle ASGI réserve le robot et le thread de mission publie le verdict."""

    def __init__(
        self,
        api_factory: Callable[[], SandboxClient],
        observer_factory: Callable[[SandboxClient], SceneObserver],
        verifier_factory: Callable[[Any], ResultVerifier],
        modeles_factory: Callable[[], list[tuple[str, TextModel]]],
        grasp_check_factory: Callable[[Any, SceneObserver], Callable[..., Any] | None] = lambda api, obs: None,
    ):
        self.api_factory = api_factory
        self.observer_factory = observer_factory
        self.verifier_factory = verifier_factory
        self.grasp_check_factory = grasp_check_factory
        self.modeles_factory = modeles_factory
        self.robot = _RobotMission(api_factory)
        self.agent = self._nouvel_agent()
        self.journaux = JournauxMissions()
        self.verrou_mission = threading.Lock()
        self.verrou_etat = threading.Lock()
        self.verrou_images = threading.Lock()
        self.mission_id: str | None = None
        self.debut_journal_mission = 0
        self.scenario: str | None = None
        self.seed: int | None = None
        self.thread_mission: threading.Thread | None = None
        self.chargement = False
        self.arrets_en_cours = 0
        self.etat_arret: str | None = None
        # Créé à la première image : il ne passe ni par le contrôle d'arrêt de la mission ni par son verrou.
        self.api_images: SandboxClient | None = None
        self.api_etat: SandboxClient | None = None
        self.etat_robot: tuple[list[dict[str, Any]] | None, dict[str, float] | None] = (None, None)
        self.tache_etat: asyncio.Task | None = None
        self.prochaine_lecture_etat = 0.0

    def _nouvel_agent(self) -> _AgentInterface:
        # Le vérificateur et le contrôle de prise passent par _RobotMission :
        # leurs mouvements (vue dégagée) restent soumis à l'arrêt d'urgence.
        observateur = self.observer_factory(self.robot.api)
        return _AgentInterface(
            self.robot,
            observateur,
            self.verifier_factory(self.robot),
            self.grasp_check_factory(self.robot, observateur),
            self.modeles_factory,
        )

    def _reserver_robot(self) -> None:
        self._constater_fin_mission()
        if self.thread_mission is not None:
            raise HTTPException(409, "Une mission est déjà en cours.")
        if self.chargement or self.arrets_en_cours:
            raise HTTPException(409, "Une opération sur le robot est déjà en cours.")

    def _lire_etat_robot(self) -> tuple[list[dict[str, Any]] | None, dict[str, float] | None]:
        with self.verrou_etat:
            if self.api_etat is None:
                self.api_etat = self.api_factory()
            etat = self.api_etat.get_state()
        angles = etat.get("joints", {}).get("data") or {}
        limites = {**JOINT_LIMITS, "gripper": GRIPPER_LIMIT}
        articulations = [
            {"name": nom, "value": math.radians(angles[nom]),
             "min": math.radians(minimum), "max": math.radians(maximum)}
            for nom, (minimum, maximum) in limites.items()
            if isinstance(angles.get(nom), (int, float)) and math.isfinite(angles[nom])
        ]
        pose = {
            nom: valeur for nom, valeur in (etat.get("pose", {}).get("data") or {}).items()
            if isinstance(valeur, (int, float)) and math.isfinite(valeur)
        }
        return articulations or None, pose or None

    async def _rafraichir_etat_robot(self) -> None:
        try:
            self.etat_robot = await run_in_threadpool(self._lire_etat_robot)
        except (SandboxError, AttributeError, KeyError, TypeError, ValueError):
            self.etat_robot = (None, None)

    async def lire_etat(self, requete: Request) -> JSONResponse:
        try:
            since = int(requete.query_params.get("since", "0"))
            messages_since = int(requete.query_params.get("messages_since", "0"))
        except ValueError as exc:
            raise HTTPException(400, "Les curseurs doivent être des entiers positifs ou nuls.") from exc
        if min(since, messages_since) < 0:
            raise HTTPException(400, "Les curseurs doivent être des entiers positifs ou nuls.")

        maintenant = time.monotonic()
        if maintenant >= self.prochaine_lecture_etat and (self.tache_etat is None or self.tache_etat.done()):
            self.prochaine_lecture_etat = maintenant + 0.5
            self.tache_etat = asyncio.create_task(self._rafraichir_etat_robot())

        self._constater_fin_mission()
        en_mission = self.thread_mission is not None
        agent = self.agent
        # Copier le journal avant de lire le plan, publié avant sa première étape.
        journal = agent.journal.copy()
        messages = agent.messages.copy()
        # La dernière photo reste affichée pendant le mouvement.
        scene = agent.scene or agent.scene_before
        plan = agent.executed_plan or agent.plan
        # Le verdict d’une tentative peut encore être annulé par un arrêt.
        resultat = None if en_mission else agent.result
        en_mouvement = self.robot.en_mouvement
        if en_mission:
            etat_agent = "executing" if en_mouvement else "thinking"
        elif resultat is None:
            etat_agent = "idle"
        else:
            etat_agent = {
                "success": "done",
                "failure": "error",
                "clarification_needed": "waiting_user",
            }[resultat.status]

        etat_robot = "error" if self.robot.erreur_mouvement else "idle"
        if en_mouvement:
            etat_robot = "moving"
        if self.etat_arret is not None:
            etat_robot = self.etat_arret

        return JSONResponse({
            "mission": {
                "id": self.mission_id, "running": en_mission,
                "journal_start": self.debut_journal_mission,
                "scenario": self.scenario, "seed": self.seed,
                # Chargement de scénario en cours : toute page ouverte bloque ses commandes.
                "loading": self.chargement,
            },
            "system": {
                "agent": etat_agent, "robot": etat_robot,
                "vision": "ready" if scene is not None else "unknown",
            },
            "scene": scene.model_dump(mode="json") if scene is not None else None,
            "plan": plan.model_dump(mode="json") if plan is not None else None,
            "result": resultat.model_dump(mode="json") if resultat is not None else None,
            "joints": self.etat_robot[0],
            "pose": self.etat_robot[1],
            "fournisseur": agent.fournisseur,
            "messages": messages[messages_since:],
            "messages_next": len(messages),
            "journal": [ligne.to_dict() for ligne in journal[since:]],
            "next": len(journal),
        })

    def _charger_scenario(self, scenario: str, seed: int) -> None:
        if not self.robot.api.load_scenario(scenario, seed):
            raise SandboxError("Chargement refusé par la sandbox.")
        self.robot.move_pose(*SAFE_POSE)

    async def charger_scenario(self, requete: Request) -> JSONResponse:
        scenario = requete.path_params["id"]
        if scenario not in SCENARIO_IDS:
            raise HTTPException(400, "Le scénario doit être compris entre S1 et S9.")
        seed = (await _lire_corps(requete)).get("seed")
        if seed is not None and type(seed) is not int:
            raise HTTPException(400, "La seed doit être un entier.")

        if seed is None:
            seed = random.randint(0, 9999)
        with self.verrou_mission:
            self.journaux.evenement("chargement_scenario", self.agent.trace, scenario=scenario, seed=seed)
        self._reserver_robot()
        etat_arret_precedent = self.etat_arret
        self.etat_arret = None
        self.robot.arret.clear()
        self.robot.erreur_mouvement = False
        self.chargement = True
        try:
            try:
                await run_in_threadpool(self._charger_scenario, scenario, seed)
                self.robot.verifier_arret()
            except Exception as exc:
                if etat_arret_precedent is not None and not self.robot.arret.is_set():
                    self.robot.arret.set()
                    self.etat_arret = etat_arret_precedent
                raise HTTPException(
                    502, f"La sandbox n'a pas terminé le chargement du scénario. {str(exc) or type(exc).__name__}"
                ) from exc
            self.agent = self._nouvel_agent()
            self.debut_journal_mission = 0
            self.scenario, self.seed = scenario, seed
        finally:
            self.chargement = False
        return JSONResponse({"scenario": scenario, "seed": seed})

    async def lancer_mission(self, requete: Request) -> JSONResponse:
        return await self._demarrer(requete, "phrase", reponse=False)

    async def repondre(self, requete: Request) -> JSONResponse:
        return await self._demarrer(requete, "text", reponse=True)

    async def _demarrer(self, requete: Request, champ: str, reponse: bool) -> JSONResponse:
        phrase = (await _lire_corps(requete)).get(champ)
        if not isinstance(phrase, str) or not phrase.strip():
            message = "La réponse est vide." if reponse else "La consigne est vide."
            raise HTTPException(400, message)
        self._reserver_robot()
        agent = self.agent
        if reponse and (agent.result is None or agent.result.status != "clarification_needed"):
            raise HTTPException(409, "Aucune question n'attend de réponse.")

        phrase = phrase.strip()
        agent.reponse = reponse
        if not reponse:
            agent.consigne = phrase
        agent.fournisseur = None
        agent.scene = agent.plan = agent.plan_id = None
        agent.scene_before = agent.executed_plan = None
        agent._plans.clear()
        agent.result = None
        agent.attempts = 0
        self.mission_id = uuid4().hex
        self.debut_journal_mission = len(agent.journal)
        if self.journaux.dossier is not None:
            agent.trace = JournalMission(
                self.journaux, self.journaux.dossier, self.mission_id, self.scenario, self.seed,
                agent.consigne, phrase if reponse else None,
            )
            agent.trace.ligne("debut", **agent.trace.entete)
        thread = threading.Thread(
            target=self._executer_mission, args=(agent, phrase),
            name=self.mission_id, daemon=True,
        )
        thread.start()
        self.thread_mission = thread
        return JSONResponse({"id": self.mission_id}, status_code=202)

    def _photographier(self, trace: JournalMission, moment: str) -> None:
        try:
            articulations, pose = self._lire_etat_robot()
        except Exception:
            articulations, pose = None, None
        trace.ligne("etat_bras", moment=moment, articulations=articulations, pose=pose)
        if self.journaux.images:
            try:
                png = self._lire_image("top_rgb")
            except Exception:
                return
            trace.image(moment, png)

    def _executer_mission(self, agent: _AgentInterface, phrase: str) -> None:
        trace = agent.trace
        erreur = None
        if isinstance(self.robot.api, _ClientMission):
            self.robot.api.rearmer()
        if trace is not None:
            self._photographier(trace, "avant")
        try:
            self.robot.verifier_arret()
            agent.process_instruction(phrase)
        except Exception as exc:
            erreur = f"Échec de la mission. {str(exc) or type(exc).__name__}"
        if trace is not None:
            self._photographier(trace, "apres")

        # Un arrêt enregistré avant le verdict fait partie de la mission.
        with self.verrou_mission:
            interruption = self.robot.arret.is_set()
            if interruption:
                erreur = _MESSAGE_ARRET
            if erreur is not None:
                agent._log("mission", {}, error=erreur)
                if interruption or agent.result is None or agent.result.status != "failure":
                    agent.result = MissionResult(
                        status="failure", attempts=agent.attempts, last_error=erreur, explanation=erreur
                    )
            if agent.result is not None:
                agent._publier_message(_MESSAGE_ARRET if interruption else conclusion(agent.result, agent.commentaire))
            if trace is not None and agent.result is not None:
                trace.terminer(agent.result, agent.fournisseur)
            agent.trace = None

    def _constater_fin_mission(self) -> None:
        if self.thread_mission is not None and not self.thread_mission.is_alive():
            self.thread_mission = None

    async def lire_journal(self, requete: Request) -> Response:
        fichier = await run_in_threadpool(self.journaux.lire, requete.path_params["id"])
        if fichier is None:
            raise HTTPException(404, "Journal inconnu.")
        nom, contenu = fichier
        return Response(contenu, media_type="application/x-ndjson", headers={
            "Content-Disposition": f'attachment; filename="{nom}"',
            "Cache-Control": "no-store",
        })

    def _arreter_sandbox(self) -> None:
        # SandboxClient.stop confirme par l'absence d'exception et renvoie None.
        if self.api_factory().stop() is False:
            raise SandboxError("Arrêt refusé par la sandbox.")

    async def arreter(self, requete: Request) -> JSONResponse:
        self._constater_fin_mission()
        with self.verrou_mission:
            self.robot.arret.set()
            self.journaux.evenement("arret_urgence", self.agent.trace)
        self.arrets_en_cours += 1
        try:
            await run_in_threadpool(self._arreter_sandbox)
        except Exception as exc:
            if self.etat_arret != "stopped":
                self.etat_arret = "error"
            raise HTTPException(502, f"Arrêt d'urgence impossible. {exc}") from exc
        finally:
            self.arrets_en_cours -= 1
        self.etat_arret = "stopped"
        return JSONResponse({"stopped": True})

    def _lire_image(self, vue: str) -> bytes:
        with self.verrou_images:
            if self.api_images is None:
                self.api_images = self.api_factory()
            return self.api_images.get_image(vue)

    async def lire_profondeur(self, requete: Request) -> Response:
        try:
            png = await run_in_threadpool(self._lire_image, "top_depth")
        except Exception as exc:
            raise HTTPException(502, f"Profondeur indisponible. {exc}") from exc
        return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})


def create_app(
    api_factory: Callable[[], SandboxClient] = SandboxClient,
    observer_factory: Callable[[SandboxClient], SceneObserver] = _creer_observateur,
    verifier_factory: Callable[[Any], ResultVerifier] = _creer_verificateur,
    modeles_factory: Callable[[], list[tuple[str, TextModel]]] = modeles_configures,
    grasp_check_factory: Callable[[Any, SceneObserver], Callable[..., Any] | None] = _creer_controle_prise,
) -> Starlette:
    """Construit le serveur avec des dépendances remplaçables pour les tests."""
    interface = _Interface(
        api_factory, observer_factory, verifier_factory, modeles_factory, grasp_check_factory,
    )
    origine_env = os.environ.get("UI_ALLOWED_ORIGINS")
    origines = (
        _ORIGINES if origine_env is None
        else [origine.strip() for origine in origine_env.split(",") if origine.strip()]
    )
    app = Starlette(
        routes=[
            Route("/ui/state", interface.lire_etat, methods=["GET"]),
            Route("/ui/scenario/{id}", interface.charger_scenario, methods=["POST"]),
            Route("/ui/mission", interface.lancer_mission, methods=["POST"]),
            Route("/ui/answer", interface.repondre, methods=["POST"]),
            Route("/ui/stop", interface.arreter, methods=["POST"]),
            Route("/ui/log/{id}", interface.lire_journal, methods=["GET"]),
            Route("/ui/depth", interface.lire_profondeur, methods=["GET"]),
        ],
        middleware=[
            Middleware(
                _CorsJSON, allow_origins=origines,
                allow_methods=["GET", "POST", "OPTIONS"], allow_headers=["Content-Type"],
            ),
        ],
        exception_handlers={HTTPException: _erreur_http, Exception: _erreur_interne},
    )
    app.router.redirect_slashes = False
    return app


def main() -> None:
    """Démarre le serveur HTTP, sur l'interface de bouclage par défaut."""
    import uvicorn

    host = os.environ.get("UI_HOST", "127.0.0.1")
    port = int(os.environ.get("UI_PORT", "8791"))
    uvicorn.run(create_app(), host=host, port=port)


if __name__ == "__main__":
    main()

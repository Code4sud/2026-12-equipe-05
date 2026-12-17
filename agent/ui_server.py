"""Backend HTTP de l'interface de démo du bras SO-101F.

Lancement depuis la racine du dépôt avec ``python -m agent.ui_server``.
``UI_HOST`` vaut 127.0.0.1 et ``UI_PORT`` vaut 8791 par défaut.
``UI_ALLOWED_ORIGINS`` remplace les origines CORS (séparées par des virgules).
``SCENE_FILE`` fournit une scène JSON à la place des caméras.
``GEMINI_API_KEY`` (et ``GEMINI_MODEL``, défaut gemini-3.5-flash-lite) active un
modèle de secours : Oreus d'abord, Gemini s'il tombe, puis le déterministe.

GET /ui/state?since=n&messages_since=m lit l'état, le journal et les
messages du modèle à partir des deux curseurs. Un chargement de scénario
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

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from agent.agent import MOTION_TOOLS, Agent, FallbackToolModel, ToolCall, ToolCallingModel
from agent.mcp_server import FileSceneObserver
from agent.models import Instruction, MissionResult, Scene
from agent.oreus import OreusError, OreusToolModel, make_model
from agent.perception import AlwaysSuccessVerifier, ResultVerifier, SceneObserver
from config.settings import GRIPPER_LIMIT, JOINT_LIMITS, SAFE_POSE, SCENARIO_IDS
from robot.robot_api import SandboxClient, SandboxError
from verification import GraspChecker, SceneVerifier
from vision import calibration, vision

_ORIGINES = ("http://127.0.0.1:8765", "http://localhost:8765", "https://code4sud.github.io")
_MESSAGE_ARRET = "Mission interrompue par l'arrêt d'urgence."
# Point d'accès compatible OpenAI de Gemini : l'adaptateur d'Oreus s'en sert tel quel.
_GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
_GEMINI_MODELE = "gemini-3.5-flash-lite"


class _GeminiToolModel(OreusToolModel):
    """Adaptateur d'Oreus pointé sur Gemini, qui renvoie les thought_signature.

    Gemini 3 joint une signature (``extra_content``) à chaque appel d'outil et
    refuse le tour suivant si elle manque. L'historique est reconstruit par
    ``Agent.run_agent``, qui ne garde que le nom et les arguments : on retient
    donc les signatures, dans l'ordre des appels, pour les réinjecter.
    Une instance par mission (l'usine est appelée à chaque mission).
    """

    def __init__(self, **kwargs: Any):
        super().__init__(**kwargs)
        self._signatures: list[Any] = []

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            message = super()._post(payload)
        except OreusError as exc:
            raise OreusError(str(exc).replace("Oreus", "Gemini", 1)) from exc
        appels = message.get("tool_calls") or []
        if appels:
            self._signatures.append(appels[0].get("extra_content"))
        return message

    def _messages(self, history: list[dict[str, Any]]) -> list[dict[str, Any]]:
        messages = super()._messages(history)
        rang = 0
        for message in messages:
            if message.get("role") != "assistant" or not message.get("tool_calls"):
                continue
            signature = self._signatures[rang] if rang < len(self._signatures) else None
            if signature:
                premier, *suite = message["tool_calls"]
                message["tool_calls"] = [{**premier, "extra_content": signature}, *suite]
            rang += 1
        return messages


def _creer_gemini() -> ToolCallingModel | None:
    """Modèle de secours pour les essais et la démo, si GEMINI_API_KEY est défini.

    Oreus reste le modèle prévu ; Gemini ne sert que s'il tombe en panne.
    """
    cle = os.environ.get("GEMINI_API_KEY", "").strip()
    if not cle:
        return None
    return _GeminiToolModel(
        base_url=os.environ.get("GEMINI_BASE_URL", "").strip() or _GEMINI_URL,
        api_key=cle,
        model=os.environ.get("GEMINI_MODEL", "").strip() or _GEMINI_MODELE,
    )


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


class _AgentInterface(Agent):
    """Relie la réponse HTTP à la précision gardée en mémoire par l'agent."""

    def __init__(
        self,
        robot: _RobotMission,
        observer: SceneObserver,
        verifier: ResultVerifier,
        grasp_check: Callable[..., Any] | None = None,
    ):
        super().__init__(api=robot, observer=observer, verifier=verifier, grasp_check=grasp_check)
        self.robot = robot
        self.reponse = False

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        self.robot.verifier_arret()
        return super().call_tool(name, arguments)

    def _read_consigne(self, phrase: str) -> Instruction:
        if not self.reponse:
            return super()._read_consigne(phrase)
        self.instruction = self.memory.resolve(phrase, self._require_scene())
        self.memory.remember(self.instruction)
        return self.instruction

    def _ask_clarification(self, question: str) -> dict[str, Any]:
        resultat = super()._ask_clarification(question)
        if self.memory.pending is None and self.instruction is not None:
            self.memory.pending = self.instruction.model_copy(
                update={"clarification_needed": resultat["question"]}
            )
        return resultat

    def run_agent(
        self, phrase: str, model: ToolCallingModel | None = None, max_steps: int = 12
    ) -> MissionResult:
        modele = model if model is not None else _ModeleLocal(self)
        return super().run_agent(phrase, model=modele, max_steps=max_steps)


class _ModeleLocal:
    """Joue le script de repli sur le journal de cette mission."""

    def __init__(self, agent: Agent):
        self.agent = agent
        self.debut = len(agent.journal)

    def next_step(self, history: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ToolCall | str:
        outils_appeles = {ligne.name: ligne for ligne in self.agent.journal[self.debut:]}
        mouvement = outils_appeles.get("move_robot")
        if mouvement is not None and mouvement.error is not None:
            return ""
        for nom in FallbackToolModel.SCRIPT:
            if nom not in outils_appeles:
                return ToolCall(name=nom)
        return ""


class _ModeleSurveille:
    """Retient les pannes du modèle, absorbées par Agent.run_agent.

    Une panne est une exception, ou un simple texte rendu sans verdict au lieu
    d'un appel d'outil (Oreus répond « Model provider request failed » quand
    son fournisseur tombe). Elle ne compte que tant qu'aucun mouvement n'est
    parti : la mission passe alors au niveau suivant (Gemini, puis le
    déterministe). Après un mouvement, pas de repli, pour ne pas rejouer le dépôt.
    """

    def __init__(self, modele: ToolCallingModel, agent: _AgentInterface, nom: str = "Oreus"):
        self.modele = modele
        self.agent = agent
        self.nom = nom
        self.debut = len(agent.journal)
        self.erreur: Exception | None = None

    def _mouvement_lance(self) -> bool:
        return any(ligne.name in MOTION_TOOLS for ligne in self.agent.journal[self.debut:])

    def next_step(self, history: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ToolCall | str:
        self.agent.robot.verifier_arret()
        resultat = self.agent.result
        if resultat is not None and resultat.status == "clarification_needed":
            return ""
        try:
            decision = self.modele.next_step(history, tools)
            if not isinstance(decision, (str, ToolCall)):
                raise OreusError(f"Décision du modèle {self.nom} illisible.")
            if isinstance(decision, str) and self.agent.result is None and not self._mouvement_lance():
                self.erreur = OreusError(f"{self.nom} a répondu sans appeler d'outil : {decision[:200]}")
            return decision
        except Exception as exc:
            if not self._mouvement_lance():
                self.erreur = exc
            raise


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
    """Les routes et la publication du verdict s'exécutent sur la boucle ASGI."""

    def __init__(
        self,
        api_factory: Callable[[], SandboxClient],
        observer_factory: Callable[[SandboxClient], SceneObserver],
        verifier_factory: Callable[[Any], ResultVerifier],
        model_factory: Callable[[], ToolCallingModel | None],
        fallback_model_factory: Callable[[], ToolCallingModel | None] = lambda: None,
        grasp_check_factory: Callable[[Any, SceneObserver], Callable[..., Any] | None] = lambda api, obs: None,
    ):
        self.api_factory = api_factory
        self.observer_factory = observer_factory
        self.verifier_factory = verifier_factory
        self.grasp_check_factory = grasp_check_factory
        self.model_factory = model_factory
        self.fallback_model_factory = fallback_model_factory
        self.robot = _RobotMission(api_factory)
        self.agent = self._nouvel_agent()
        self.compteur = 0
        self.mission_id: str | None = None
        self.debut_journal_mission = 0
        self.scenario: str | None = None
        self.seed: int | None = None
        self.thread_mission: threading.Thread | None = None
        self.erreur_mission: str | None = None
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
        )

    def _reserver_robot(self) -> None:
        self._publier_fin_mission()
        if self.thread_mission is not None:
            raise HTTPException(409, "Une mission est déjà en cours.")
        if self.chargement or self.arrets_en_cours:
            raise HTTPException(409, "Une opération sur le robot est déjà en cours.")

    def _lire_etat_robot(self) -> tuple[list[dict[str, Any]] | None, dict[str, float] | None]:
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

        self._publier_fin_mission()
        en_mission = self.thread_mission is not None
        agent = self.agent
        # Copier le journal avant de lire le plan, publié avant sa première étape.
        journal = agent.journal.copy()
        messages = agent.messages.copy()
        # La dernière photo reste affichée pendant le mouvement.
        scene = agent.scene or agent.scene_before
        plan, resultat = agent.executed_plan or agent.plan, agent.result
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

        self._reserver_robot()
        etat_arret_precedent = self.etat_arret
        self.etat_arret = None
        self.robot.arret.clear()
        self.robot.erreur_mouvement = False
        self.chargement = True
        try:
            if seed is None:
                seed = random.randint(0, 9999)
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

        agent.reponse = reponse
        agent.scene = agent.plan = agent.plan_id = None
        agent.scene_before = agent.executed_plan = None
        agent._plans.clear()
        agent.result = None
        agent.attempts = 0
        self.compteur += 1
        self.mission_id = f"m{self.compteur}"
        self.debut_journal_mission = len(agent.journal)
        self.erreur_mission = None
        thread = threading.Thread(
            target=self._executer_mission, args=(agent, phrase.strip()),
            name=self.mission_id, daemon=True,
        )
        thread.start()
        self.thread_mission = thread
        return JSONResponse({"id": self.mission_id}, status_code=202)

    def _executer_mission(self, agent: _AgentInterface, phrase: str) -> None:
        try:
            self.robot.verifier_arret()
            if agent.reponse:
                agent.process_instruction(phrase)
            else:
                self._executer_avec_repli(agent, phrase)
        except Exception as exc:
            self.erreur_mission = f"Échec de la mission. {str(exc) or type(exc).__name__}"

    def _executer_avec_repli(self, agent: _AgentInterface, phrase: str) -> None:
        """Oreus, puis Gemini (secours), puis le traitement déterministe.

        Chaque bascule laisse une ligne ``repli_oreus`` ou ``repli_gemini`` dans
        le journal, avec la panne en ``error`` : l'écran dit quel niveau a décidé.
        """
        nb_tours, attente = len(agent.memory.turns), agent.memory.pending

        def repartir_de_zero() -> None:
            # Le niveau suivant réobserve et n'enregistre qu'une fois la consigne.
            del agent.memory.turns[nb_tours:]
            agent.memory.pending = attente
            agent.scene = agent.plan = agent.plan_id = None
            agent.scene_before = agent.executed_plan = None
            agent._plans.clear()

        niveaux = (("Oreus", self.model_factory), ("Gemini", self.fallback_model_factory))
        modeles: list[tuple[str, ToolCallingModel]] = []
        for nom, fabrique in niveaux:
            try:
                modele = fabrique()
            except Exception as exc:
                agent._log(f"repli_{nom.lower()}", {}, result="Modèle non configuré.", error=str(exc))
                continue
            if modele is not None:
                modeles.append((nom, modele))

        if not modeles:
            # Aucun modèle : script d'outils local, sans LLM.
            agent.run_agent(phrase, model=None)
            return

        for position, (nom, modele) in enumerate(modeles):
            if position:
                repartir_de_zero()
            surveille = _ModeleSurveille(modele, agent, nom)
            try:
                agent.run_agent(phrase, model=surveille)
                erreur = surveille.erreur
            except OreusError as exc:
                erreur = exc
            if erreur is None:
                return
            self.robot.verifier_arret()
            suivant = modeles[position + 1][0] if position + 1 < len(modeles) else "le traitement déterministe"
            agent._log(f"repli_{nom.lower()}", {}, result=f"Nouvel essai avec {suivant}.", error=str(erreur))

        repartir_de_zero()
        agent.process_instruction(phrase)

    def _publier_fin_mission(self) -> None:
        # Côté HTTP, on constate la fin du thread sans attendre ni prendre son verrou.
        if self.thread_mission is None or self.thread_mission.is_alive():
            return
        agent = self.agent
        interruption = self.robot.arret.is_set()
        erreur = _MESSAGE_ARRET if interruption else self.erreur_mission
        if erreur is not None:
            agent._log("mission", {}, error=erreur)
            if interruption or agent.result is None or agent.result.status != "failure":
                agent.result = MissionResult(
                    status="failure", attempts=agent.attempts, last_error=erreur, explanation=erreur
                )
        self.thread_mission = None

    def _arreter_sandbox(self) -> None:
        # SandboxClient.stop confirme par l'absence d'exception et renvoie None.
        if self.api_factory().stop() is False:
            raise SandboxError("Arrêt refusé par la sandbox.")

    async def arreter(self, requete: Request) -> JSONResponse:
        self._publier_fin_mission()
        self.robot.arret.set()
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

    def _lire_profondeur(self) -> bytes:
        if self.api_images is None:
            self.api_images = self.api_factory()
        return self.api_images.get_image("top_depth")

    async def lire_profondeur(self, requete: Request) -> Response:
        try:
            png = await run_in_threadpool(self._lire_profondeur)
        except Exception as exc:
            raise HTTPException(502, f"Profondeur indisponible. {exc}") from exc
        return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})


def create_app(
    api_factory: Callable[[], SandboxClient] = SandboxClient,
    observer_factory: Callable[[SandboxClient], SceneObserver] = _creer_observateur,
    verifier_factory: Callable[[Any], ResultVerifier] = _creer_verificateur,
    model_factory: Callable[[], ToolCallingModel | None] = make_model,
    fallback_model_factory: Callable[[], ToolCallingModel | None] = _creer_gemini,
    grasp_check_factory: Callable[[Any, SceneObserver], Callable[..., Any] | None] = _creer_controle_prise,
) -> Starlette:
    """Construit le serveur avec des dépendances remplaçables pour les tests."""
    interface = _Interface(
        api_factory, observer_factory, verifier_factory, model_factory,
        fallback_model_factory, grasp_check_factory,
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

"""Agent unique de la mission (issue #8).

Un seul modèle orchestre, et il n'a que six outils à sa disposition :

``observe_scene``, ``detect_objects``, ``move_robot``, ``control_gripper``,
``verify_result``, ``ask_clarification``.

Séparation des rôles tenue par ce module :

- le modèle ne voit jamais l'URL de la sandbox et ne compose aucune requête
  HTTP : seul le Python appelle ``SandboxClient`` ;
- ``move_robot`` n'accepte pas de pose libre. Il exécute un plan passé par
  ``validate_plan`` puis converti par ``to_controller_steps`` ;
- ``control_gripper`` ne prend qu'un état ``open`` ou ``closed``, jamais un angle ;
- une ambiguïté s'arrête sur ``ask_clarification``, sans aucun mouvement ;
- une erreur du contrôleur déclenche ``emergency_stop``, puis est remontée
  dans le journal et dans ``MissionResult.last_error``.

Chaque appel d'outil est journalisé (nom, arguments, résultat ou erreur,
horodatage) dans ``Agent.journal``, formaté pour l'interface de démo (#15).
"""

from __future__ import annotations

import json
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Protocol

from pydantic import BaseModel, ConfigDict, Field

from agent.memory import ConversationMemory
from agent.models import Instruction, MissionResult, Plan, PlanAction, Scene
from agent.nlp_parser import (
    InstructionParseError,
    LanguageModel,
    detect_ambiguity,
    parse_instruction,
)
from agent.perception import ResultVerifier, SceneObserver
from agent.planner import (
    PlanningError,
    ReachError,
    build_plan,
    next_action,
    plan_move,
    replan,
    to_controller_steps,
    validate_plan,
)
from agent.suivi_tri import SuiviTri
from config import settings
from config.settings import APPROACH_Z, GRIPPER_GRASP, GRIPPER_OPEN, MAX_ATTEMPTS
from robot.kinematics import jaw_offset_for, vertical_path
from robot.robot_api import SandboxClient, SandboxError, SandboxRestartedError
from robot.robot_controller import GraspFailedError, clear_view, execute_plan
from robot.safety import SafetyError, emergency_stop

# Outils exposés au modèle, et rien d'autre.
TOOL_NAMES = (
    "observe_scene",
    "detect_objects",
    "move_robot",
    "control_gripper",
    "verify_result",
    "ask_clarification",
)

# Outils qui peuvent déplacer le robot.
MOTION_TOOLS = ("move_robot", "control_gripper")

# Arguments acceptés par outil. Tout autre mot-clé est refusé : ce garde-fou
# empêche une pose libre, un angle de pince ou une URL de passer par le modèle.
_ALLOWED_ARGS: dict[str, frozenset[str]] = {
    "observe_scene": frozenset(),
    "detect_objects": frozenset(),
    "move_robot": frozenset({"plan_id"}),
    "control_gripper": frozenset({"state"}),
    "verify_result": frozenset(),
    "ask_clarification": frozenset({"question"}),
}

# Mots-clés visés par un refus explicite, pour un message lisible dans le journal.
_FORBIDDEN_ARGS = frozenset(
    {
        "x", "y", "z", "pose", "position", "joints", "joint", "angle", "degrees",
        "gripper", "base_url", "url", "endpoint", "path", "method", "payload", "host",
    }
)

GRIPPER_STATES = ("open", "closed")

# Échecs du contrôleur : le mouvement est coupé puis la mission repart ou s'arrête.
# MotionFailedError et NotReadyError sont des SandboxError côté client #3.
_CONTROLLER_ERRORS = (SandboxError, TimeoutError, SafetyError)

# Caméra injoignable, réponse non PNG, image ou scène illisible.
_OBSERVATION_ERRORS = (SandboxError, TimeoutError, ValueError)

_SYSTEM_PROMPT = """Tu pilotes un bras robotisé par outils interposés.
Tu observes, tu choisis, tu commandes via move_robot et control_gripper, tu vérifies.
Tu n'envoies jamais de coordonnées, d'angles, d'URL ou de requête HTTP : un plan
validé côté serveur fait le déplacement. Si la cible est ambiguë, appelle
ask_clarification et n'agis pas. Avant chaque appel d'outil, écris en une phrase
courte ce que tu fais et pourquoi : l'utilisateur la lit dans la conversation.
Après vérification, résume le résultat à l'utilisateur."""


class AgentError(RuntimeError):
    """La mission ne peut pas continuer (consigne incomprise, cible manquante)."""


class ToolRefused(AgentError):
    """Appel d'outil refusé : outil inconnu, argument interdit ou plan invalide."""


class ReachRefused(ToolRefused):
    """Le planificateur a refusé la portée de la saisie ou du dépôt."""


class GraspError(AgentError):
    """La saisie a échoué de nouveau après la reprise locale."""


class ObservationError(AgentError):
    """La scène n'a pas pu être lue : caméra injoignable ou image illisible."""


class ToolCall(BaseModel):
    """Décision du modèle : un appel d'outil."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=dict)
    content: str = ""


class ToolLog(BaseModel):
    """Une ligne du journal, consommée par l'interface de démo (#15)."""

    index: int
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    result: Any = None
    error: str | None = None
    timestamp: float
    at: str

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump()


class ToolCallingModel(Protocol):
    """Modèle à appels d'outils : il reçoit l'historique et les schémas d'outils.

    ``next_step`` renvoie soit un ``ToolCall``, soit un message final en chaîne.
    Aucun accès réseau n'est imposé ici : l'adaptateur Oreus (``agent/oreus.py``)
    et ``FallbackToolModel`` implémentent ce protocole.
    """

    def next_step(
        self,
        history: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> ToolCall | str: ...


# --- schémas remis au modèle ----------------------------------------------------

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "observe_scene",
        "description": "Relit la scène sur les caméras. Renvoie objets et plateaux, jamais une image brute.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "detect_objects",
        "description": "Résumé des objets et plateaux détectés, avec leur position en mètres base_link.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "move_robot",
        "description": (
            "Exécute le plan déjà calculé par le planificateur. "
            "Ne fournis ni coordonnées, ni plan : un plan_id suffit, ou aucun argument."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "plan_id": {"type": "string", "description": "Identifiant du plan déjà construit."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "control_gripper",
        "description": "Ouvre ou ferme la pince. Un état seulement, jamais un angle.",
        "input_schema": {
            "type": "object",
            "properties": {"state": {"type": "string", "enum": list(GRIPPER_STATES)}},
            "required": ["state"],
            "additionalProperties": False,
        },
    },
    {
        "name": "verify_result",
        "description": "Confronte la scène finale à la consigne et rend le verdict.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "ask_clarification",
        "description": "Pose une question à l'utilisateur et arrête toute action.",
        "input_schema": {
            "type": "object",
            "properties": {"question": {"type": "string"}},
            "required": ["question"],
            "additionalProperties": False,
        },
    },
]


# --- agent ----------------------------------------------------------------------


class Agent:
    """Un seul agent décide, et seul le Python parle à la sandbox."""

    def __init__(
        self,
        api: Any,
        observer: Any,
        verifier: Any,
        memory: ConversationMemory | None = None,
        parser: LanguageModel | None = None,
        max_attempts: int = MAX_ATTEMPTS,
        grasp_check: Callable[[Any, Scene], Any] | None = None,
    ):
        """``grasp_check(action, scene_avant)`` contrôle la prise entre la saisie
        et le dépôt (``verification.GraspChecker``). Il renvoie un objet à
        attributs ``ok`` et ``reason``. ``None`` : saisie et dépôt s'enchaînent.
        """
        self._api = api
        self._grasp_check = grasp_check
        self._observer = observer
        self._verifier = verifier
        self.memory = memory or ConversationMemory()
        self.parser = parser
        self.max_attempts = max_attempts

        self.journal: list[ToolLog] = []
        self.messages: list[dict[str, Any]] = []
        self.scene: Scene | None = None
        self.instruction: Instruction | None = None
        self.plan: Plan | None = None
        self.plan_id: str | None = None
        # Scène et plan de la dernière exécution : le vérificateur en a besoin
        # pour savoir quel objet devait aller où (les ids changent d'une vue à l'autre).
        self.scene_before: Scene | None = None
        self.executed_plan: Plan | None = None
        self.result: MissionResult | None = None
        self.attempts = 0
        self.last_error: str | None = None
        # Déplacements d'un rangement, dans l'ordre : le compte-rendu de la mission.
        self.moves: list[dict[str, Any]] = []
        # Rangement en cours : (rang du cube déplacé, nombre de cubes à ranger).
        self.progress: tuple[int, int] | None = None
        # Plans construits sur la scène courante : une nouvelle photo les périme.
        self._plans: dict[str, Plan] = {}
        self._arm_in_view = False
        self._unclear_replies = 0

    # --- journal -------------------------------------------------------------

    def _log(self, name: str, arguments: dict[str, Any], result: Any = None, error: str | None = None) -> ToolLog:
        now = time.time()
        entry = ToolLog(
            index=len(self.journal),
            name=name,
            arguments=dict(arguments),
            result=result,
            error=error,
            timestamp=now,
            at=datetime.fromtimestamp(now, timezone.utc).isoformat(),
        )
        self.journal.append(entry)
        return entry

    def journal_dicts(self) -> list[dict[str, Any]]:
        """Journal prêt pour l'interface de démo (#15)."""
        return [entry.to_dict() for entry in self.journal]

    def motion_calls(self) -> list[ToolLog]:
        """Lignes du journal qui correspondent à un ordre de mouvement."""
        return [entry for entry in self.journal if entry.name in MOTION_TOOLS]

    # --- dispatch ------------------------------------------------------------

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        """Exécute un outil après contrôle. Un refus est journalisé comme un succès."""
        args = dict(arguments or {})
        try:
            self._check_call(name, args)
            result = getattr(self, f"_{name}")(**args)
        except AgentError as exc:
            self._log(name, args, error=str(exc))
            raise
        except Exception as exc:  # noqa: BLE001 - rien ne sort de l'agent sans être journalisé
            self._log(name, args, error=str(exc))
            raise
        self._log(name, args, result=result)
        return result

    def _check_call(self, name: str, args: dict[str, Any]) -> None:
        """Refuse un outil inconnu ou un argument qui donnerait la main au modèle."""
        if name not in TOOL_NAMES:
            raise ToolRefused(f"outil inconnu : {name!r}. Outils autorisés : {list(TOOL_NAMES)}")
        forbidden = sorted(set(args) & _FORBIDDEN_ARGS)
        if forbidden:
            raise ToolRefused(
                f"argument refusé pour {name} : {forbidden}. Le modèle ne fournit "
                "ni coordonnées, ni angles, ni URL."
            )
        unexpected = sorted(set(args) - _ALLOWED_ARGS[name])
        if unexpected:
            raise ToolRefused(f"arguments non autorisés pour {name} : {unexpected}")

    # --- outils --------------------------------------------------------------

    def _observe_scene(self) -> dict[str, Any]:
        """Relit la scène via la vision injectée (#4)."""
        self.scene = None
        self._plans.clear()
        if self._arm_in_view:
            self._clear_view()
        try:
            try:
                self.scene = self._observer.observe()
            except _OBSERVATION_ERRORS:
                self.scene = self._observer.observe()  # erreur passagère : un second essai
        except _OBSERVATION_ERRORS as exc:
            raise ObservationError(f"observation impossible : {exc}") from exc
        return _scene_summary(self.scene)

    @contextmanager
    def _suivre_etape(self, trace, *, action=None, phase=None, derniere=False):
        arguments = {
            "step": trace["action"], "target": trace["detail"],
            "action": action, "phase": phase, "last": derniere,
        }
        debut = self._log("robot_step", arguments)
        resultat = {**arguments, "start": debut.index}
        try:
            yield
        except Exception as exc:
            self._log("robot_step", resultat, error=str(exc) or type(exc).__name__)
            raise
        else:
            self._log("robot_step", resultat, result=trace)

    def _clear_view(self) -> None:
        """Sort le bras de l'image. Un échec est journalisé, puis retenté avant la photo suivante.

        Appelé après un mouvement, ou quand la consigne est claire mais la vue
        gênée. Jamais avant la première photo : une consigne ambiguë ne doit
        provoquer aucun mouvement.
        """
        try:
            clear_view(self._api, observer=self._suivre_etape)
        except _CONTROLLER_ERRORS as exc:
            self._log("clear_view", {}, error=f"échec du contrôleur, vue non dégagée : {exc}")
        else:
            self._arm_in_view = False

    def _detect_objects(self) -> dict[str, Any]:
        """Résumé des objets et plateaux. Le modèle ne reçoit pas d'image."""
        return _scene_summary(self._require_scene())

    def _publier_plan_execute(self, plan: Plan) -> None:
        """Point de publication avant la première commande du plan."""

    def _move_robot(self, plan_id: str | None = None) -> dict[str, Any]:
        """Exécute le plan du planificateur. Le modèle ne fournit pas de trajectoire."""
        scene = self._require_scene()
        try:
            resolved = self._resolve_plan(plan_id)
            steps = to_controller_steps(resolved, scene)
        except ReachError as exc:
            raise ReachRefused(str(exc)) from exc
        except PlanningError as exc:
            # Un plan refusé n'a encore rien envoyé : rien à arrêter.
            raise AgentError(f"plan refusé : {exc}") from exc
        self.scene_before = scene
        self.executed_plan = resolved
        self._publier_plan_execute(resolved)
        # Dès le premier ordre, la photo ne décrit plus la scène.
        self.scene = None
        self._arm_in_view = True
        grasps: list[dict[str, Any]] = []
        if self._grasp_check is None:
            actions = [
                index for index, action in enumerate(resolved.actions)
                for _ in range(1 if action.destination_id is None else 2)
            ]
            trace = self._execute(steps, actions)
        else:
            trace = self._execute_checked(resolved, scene, grasps)
        if steps[-1]["type"] == "place":  # après une saisie seule, l'objet reste dans la pince
            self._clear_view()
        result: dict[str, Any] = {"executed": len(trace), "steps": [entry["action"] for entry in trace]}
        if self._grasp_check is not None:
            result["grasp_checks"] = grasps
        return result

    def _execute_checked(self, plan: Plan, scene: Scene, grasps: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Action par action : saisie, contrôle de la prise, puis dépôt."""
        trace: list[dict[str, Any]] = []
        for index, action in enumerate(plan.actions):
            pick, *place = to_controller_steps(Plan(actions=[action]), scene)

            def check_before_lift(closure):
                etape = {"action": "verify_result", "detail": action.object_id}
                try:
                    with self._suivre_etape(etape, action=index, phase="pick"):
                        before_lift = getattr(self._grasp_check, "before_lift", None)
                        check = (before_lift(action, scene, closure) if before_lift is not None
                                 else self._grasp_check(action, scene))
                        grasps.append({"object": action.object_id, "ok": bool(check.ok), "reason": check.reason})
                        if not check.ok:
                            raise GraspFailedError(f"prise ratée sur {action.object_id} : {check.reason}")
                except GraspFailedError as exc:
                    return str(exc)
                return None

            try:
                trace += self._execute(
                    [{**pick, "grasp_check": check_before_lift}], [index], action_terminee=not place,
                )
            except GraspFailedError as exc:
                self._release_and_retract(None)
                self.last_error = str(exc)
                raise GraspError(self.last_error) from exc
            if place:
                trace += self._place_held(place, index)
        return trace

    def _place_held(self, place: list[dict[str, Any]], index: int) -> list[dict[str, Any]]:
        """Dépôt d'un objet tenu. Un échec avant l'ouverture de la pince est repris sur place.

        Ranger le bras emporterait l'objet hors de la table, où la photo suivante
        ne le reconnaît plus (constaté le 18 décembre).
        """
        start = len(self.journal)
        try:
            return self._execute(place, [index], park_on_error=False)
        except AgentError as exc:
            released = any(entry.name == "robot_step" and entry.arguments.get("step") == "open"
                           for entry in self.journal[start:])
            if released or isinstance(exc.__cause__, (SafetyError, SandboxRestartedError)):
                self._clear_view()
                raise
        return self._execute(place, [index])

    def _execute(
        self, steps: list[dict[str, Any]], actions: list[int], *, action_terminee: bool = True,
        park_on_error: bool = True,
    ) -> list[dict[str, Any]]:
        """Étapes du contrôleur. Un échec (MoveIt ``success: false``, timeout) coupe tout."""
        def suivre(index, trace):
            action = actions[index]
            phase = steps[index]["type"]
            derniere = trace["action"] == "retract" or (
                trace["action"] == "lift" and phase == "pick" and action_terminee
                and (index + 1 == len(actions) or actions[index + 1] != action)
            )
            return self._suivre_etape(trace, action=action, phase=phase, derniere=derniere)

        try:
            return execute_plan(self._api, steps, observer=suivre)
        except _CONTROLLER_ERRORS as exc:
            emergency_stop(self._api)
            if park_on_error:
                self._clear_view()
            self.last_error = str(exc)
            raise AgentError(f"échec du contrôleur : {exc}") from exc

    def _release_and_retract(self, pick: dict[str, Any] | None, may_hold: bool = True) -> None:
        """Après une prise ratée : pince ouverte, puis bras sorti de l'image.

        Si la pince peut tenir un objet (mauvais cube, ou bon cube mal vu), elle
        redescend d'abord à la hauteur de saisie : rien ne tombe de haut.
        """
        # Une saisie déjà rouverte et remontée peut passer directement au repli.
        if pick is None:
            self._clear_view()
            return
        try:
            release: list[dict[str, Any]] = []
            if may_hold:
                if settings.GRASP_MODE == "joints":
                    path = vertical_path(pick["x"], pick["y"], APPROACH_Z, pick["z"],
                                         yaw_deg=pick.get("yaw_deg"),
                                         jaw_offset=jaw_offset_for(pick.get("size")))
                    release = [{"type": "move_joints", "joints": joints} for joints in path]
                else:
                    release = [
                        {"type": "approach", "x": pick["x"], "y": pick["y"]},
                        {"type": "lower", "x": pick["x"], "y": pick["y"], "z": pick["z"]},
                    ]
            release.append({"type": "open"})
            execute_plan(self._api, release, observer=lambda _, trace: self._suivre_etape(trace))
        except _CONTROLLER_ERRORS as exc:
            emergency_stop(self._api)
            self._clear_view()
            raise AgentError(f"échec du contrôleur pendant le repli : {exc}") from exc
        self._clear_view()

    def _control_gripper(self, state: str) -> dict[str, Any]:
        """Ouvre ou ferme la pince. Un état, jamais un angle."""
        if state not in GRIPPER_STATES:
            raise ToolRefused(
                f"état de pince refusé : {state!r}. Seuls {list(GRIPPER_STATES)} sont "
                "acceptés, aucun angle ni degré."
            )
        if self.instruction is not None and self.executed_plan is None:
            # La pince peut être le premier mouvement demandé par le modèle.
            try:
                self._resolve_plan(None)
            except ReachError as exc:
                raise ReachRefused(str(exc)) from exc
            except PlanningError as exc:
                raise ToolRefused(f"plan refusé : {exc}") from exc
        try:
            self._api.move_gripper(gripper=GRIPPER_OPEN if state == "open" else GRIPPER_GRASP)
        except _CONTROLLER_ERRORS as exc:
            emergency_stop(self._api)
            self.last_error = str(exc)
            raise AgentError(f"échec du contrôleur : {exc}") from exc
        return {"state": state}

    def _verify_result(self) -> dict[str, Any]:
        """Nouvelle observation, puis verdict du vérificateur injecté (#10)."""
        if self.instruction is None:
            raise AgentError("aucune consigne à vérifier")
        before, plan = self.scene_before, self.executed_plan
        self.call_tool("observe_scene")
        self.result = self._verifier.verify(
            self.instruction, self._require_scene(), before=before, plan=plan
        )
        return self.result.model_dump()

    def _ask_clarification(self, question: str) -> dict[str, Any]:
        """Stop net : aucun mouvement ne sera commandé avant la réponse."""
        if not question or not question.strip():
            raise AgentError("une demande de précision doit être formulée")
        question = question.strip()
        already = (
            self.memory.turns
            and self.memory.turns[-1].role == "agent"
            and self.memory.turns[-1].text == question
        )
        if not already:
            self.memory.add_agent(question)
        self.result = MissionResult(
            status="clarification_needed",
            attempts=0,
            explanation="Aucun mouvement n'a été commandé en attendant la réponse.",
            clarification_question=question,
        )
        return {"question": question}

    # --- plan ----------------------------------------------------------------

    def _resolve_plan(self, plan_id: str | None) -> Plan:
        """Plan à exécuter, toujours revérifié contre la scène vue.

        Le modèle ne peut pas en fournir un : les points de passage viennent
        du planificateur.
        """
        scene = self._require_scene()
        if plan_id is not None:
            if plan_id not in self._plans:
                raise ToolRefused(f"plan inconnu : {plan_id!r}")
            return validate_plan(self._plans[plan_id], scene)
        if self.plan is not None and self.plan_id in self._plans:
            return validate_plan(self.plan, scene)
        if self.instruction is None:
            raise AgentError("aucune consigne : aucun plan à exécuter")
        self.plan = build_plan(self.instruction, scene)
        self.plan_id = _plan_key(self.plan)
        self._plans[self.plan_id] = self.plan
        return self.plan

    def _require_scene(self) -> Scene:
        if self.scene is None:
            self.call_tool("observe_scene")
        assert self.scene is not None
        return self.scene

    # --- mission -------------------------------------------------------------

    def _read_consigne(self, phrase: str) -> Instruction:
        """Consigne → objectif structuré, confronté à la scène réellement vue."""
        self.memory.add_user(phrase)
        # Nouvelle consigne : ni l'ancien plan ni l'ancienne photo ne valent encore.
        self.instruction = None
        self.plan = None
        self.plan_id = None
        self.scene = None
        try:
            parsed = parse_instruction(phrase, self.parser)
        except InstructionParseError as exc:
            raise AgentError(f"consigne incomprise : {exc}") from exc
        self.instruction = detect_ambiguity(parsed, self._require_scene())
        self.memory.remember(self.instruction)
        return self.instruction

    def _replan_pinned(self, suivi: SuiviTri, cible: Any) -> Plan:
        """Nouveau plan pour l'objet choisi au départ, jamais pour un voisin semblable."""
        plateau = suivi.plateau(cible)
        if cible.vu is None or plateau is None:
            absent = cible.depart.id if cible.vu is None else cible.plateau.id
            raise PlanningError(f"{absent} n'est plus visible")
        return Plan(actions=[plan_move(cible.vu, plateau, suivi.scene)])

    def _verdict(self, depart: tuple[Scene, Plan] | None = None) -> MissionResult:
        """Vérifie sur une nouvelle photo, par rapport à ``depart`` si la mission a été reprise."""
        if depart is not None:
            self.scene_before, self.executed_plan = depart
        self.call_tool("verify_result")
        assert self.result is not None
        return self.result.model_copy(update={"attempts": self.attempts})

    def _attempt(self, depart: tuple[Scene, Plan] | None = None) -> MissionResult:
        """Une tentative : plan validé sur la scène vue, exécution, vérification.

        La scène est celle de l'observation qui précède : la première consigne,
        puis une nouvelle observation avant chaque replan.
        """
        self.call_tool("move_robot")
        return self._verdict(depart)

    def _reset_mission(self) -> None:
        self.result = None
        self.last_error = None
        self.attempts = 0
        self.scene_before = None
        self.executed_plan = None
        self.moves = []
        self.progress = None

    def process_instruction(self, phrase: str) -> MissionResult:
        """Mission complète : compréhension, plan, exécution et vérification déterministes.

        Ambiguïté : ``ask_clarification`` et aucun mouvement. Échec : replan sur
        une nouvelle observation, ``max_attempts`` tentatives au maximum, puis un
        échec explicite.
        """
        self._reset_mission()
        try:
            instruction = self._read_consigne(phrase)
        except ObservationError as exc:
            return self._failure(str(exc))

        return self._run_mission(instruction)

    def answer(self, reply: str) -> MissionResult:
        """Réponse à ``ask_clarification`` (S9) : complète l'objectif, puis lance la mission.

        Une réponse incomprise repose la question sans aucun mouvement. Après
        ``max_attempts`` réponses incomprises, la mission s'arrête.
        """
        if not self.memory.waiting_for_clarification:
            raise AgentError("aucune question n'attend de réponse")
        question = self.memory.pending
        assert question is not None
        self._reset_mission()
        self._log("user_answer", {"text": reply})
        self.scene = None  # la table a pu changer pendant la question
        try:
            scene = self._require_scene()
        except ObservationError as exc:
            return self._failure(str(exc))
        try:
            instruction = self.memory.resolve(reply, scene)
        except InstructionParseError:
            instruction = question
        if instruction.clarification_needed == question.clarification_needed:
            self._unclear_replies += 1
            if self._unclear_replies >= self.max_attempts:
                return self._failure(f"réponse incomprise {self._unclear_replies} fois : mission abandonnée")
        else:
            self._unclear_replies = 0
        self.instruction = instruction
        self.memory.remember(instruction)
        return self._run_mission(instruction)

    def _run_mission(self, instruction: Instruction) -> MissionResult:
        """Objectif compris : question, rangement, ou déplacement avec reprises."""
        if instruction.clarification_needed:
            self.call_tool("ask_clarification", {"question": instruction.clarification_needed})
            assert self.result is not None
            return self.result

        # Au repos, le bras peut cacher un cube ou un plateau. Consigne claire : il
        # se pousse, puis l'ambiguïté est rejugée sur la photo dégagée.
        scene = self._require_scene()
        if any(item.partial for item in [*scene.objects, *scene.platforms]):
            self._arm_in_view = True
            try:
                self.call_tool("observe_scene")
            except ObservationError as exc:
                return self._failure(str(exc))
            instruction = self.instruction = detect_ambiguity(instruction, self._require_scene())
            if instruction.clarification_needed:
                self.memory.remember(instruction)
                self.call_tool("ask_clarification", {"question": instruction.clarification_needed})
                assert self.result is not None
                return self.result

        if instruction.action == "sort_objects":
            return self._run_sort(instruction)

        # Après un échec, on poursuit avec l'objet choisi au départ : « le plus près
        # de… » en désignerait un autre, et un objet déjà posé serait repris (constaté
        # le 18 décembre, pannes de la sandbox juste après un dépôt réussi).
        pinned = (instruction.action == "move_object" and instruction.object is not None
                  and instruction.object.quantity == "one")
        suivi: SuiviTri | None = None
        depart: tuple[Scene, Plan] | None = None

        while True:
            self.attempts += 1
            try:
                verdict = self._attempt(depart)
                if verdict.success:
                    self.result = verdict
                    return verdict
                self.last_error = verdict.last_error or verdict.explanation
            except (ReachRefused, GraspError) as exc:
                return self._failure(str(exc))
            except AgentError as exc:
                self.last_error = str(exc)

            if self.attempts >= self.max_attempts:
                break
            try:
                if pinned and depart is None and self.scene_before and self.executed_plan:
                    depart = self.scene_before, self.executed_plan
                    suivi = SuiviTri.pour_plan(depart[1], depart[0])
                self.call_tool("observe_scene")
                if suivi is not None and depart is not None:
                    suivi.mettre_a_jour(self._require_scene())
                    attente = suivi.en_attente()
                    if not attente:  # déjà posé : seule la fin du geste avait échoué
                        verdict = self._verdict(depart)
                        if verdict.success:
                            return verdict
                        self.last_error = verdict.last_error or verdict.explanation
                        break
                    self.plan = self._replan_pinned(suivi, attente[0])
                else:
                    self.plan = replan(instruction, self.scene, self.attempts)
                self.plan_id = _plan_key(self.plan)
                self._plans[self.plan_id] = self.plan
            except ReachError as exc:
                return self._failure(str(exc))
            except (PlanningError, ObservationError) as exc:
                self.last_error = str(exc)

        return self._failure(self.last_error or "mission non menée à son terme")

    def _run_sort(self, instruction: Instruction) -> MissionResult:
        """Rangement (S3, S4, S7, S8, S9) : un objet à la fois, nouvelle observation entre deux.

        Les destinations sont fixées sur la scène de départ (``SuiviTri``). À
        chaque tour, le plus dégagé des objets mal placés est déplacé. Un échec
        est retenté pour cet objet seul, au plus ``max_attempts`` fois, puis
        l'objet est abandonné sans bloquer les autres. Le verdict final compare
        la dernière photo à la scène de départ, avec tous les déplacements.
        """
        try:
            depart = self._require_scene()
            suivi = SuiviTri(instruction, depart)
        except (ObservationError, PlanningError) as exc:
            return self._sort_failure(str(exc))
        total = len(suivi.en_attente())
        # Garde-fou : chaque objet a droit à max_attempts essais.
        budget = max(1, total) * self.max_attempts
        executed: dict[str, PlanAction] = {}
        unreachable: list[str] = []

        while attente := suivi.en_attente():
            scene = suivi.scene
            candidates: dict[str, Any] = {}
            unreachable = []
            for cible in attente:
                if cible.echecs >= self.max_attempts:
                    continue
                plateau = suivi.plateau(cible)
                if cible.vu is None or plateau is None:
                    absent = cible.depart.id if cible.vu is None else cible.plateau.id
                    unreachable.append(f"{cible.depart.id} ({absent} n'est plus visible)")
                    continue
                try:
                    # Un objet caché ou hors de portée ne bloque pas les autres.
                    candidates[cible.vu.id] = (cible, plan_move(cible.vu, plateau, scene))
                except (PlanningError, SafetyError) as exc:
                    unreachable.append(f"{cible.depart.id} ({exc})")
            if not candidates or self.attempts >= budget:
                break

            action = next_action(Plan(actions=[item[1] for item in candidates.values()]), scene)
            cible = candidates[action.object_id][0]
            self.attempts += 1
            self.progress = (max(1, total - len(attente) + 1), max(total, 1))
            self.plan = Plan(actions=[action])
            self.plan_id = _plan_key(self.plan)
            self._plans[self.plan_id] = self.plan
            record = {
                "step": self.attempts,
                "object": cible.depart.id,
                "color": cible.depart.color,
                "size": cible.depart.size,
                "destination": cible.plateau.id,
                "status": "ok",
            }
            self.moves.append(record)
            if cible.au_depart:
                executed[cible.depart.id] = action.model_copy(
                    update={"object_id": cible.depart.id, "destination_id": cible.plateau.id}
                )
            try:
                self.call_tool("move_robot")
            except AgentError as exc:
                self.last_error = str(exc)
                record["status"] = f"échec : {exc}"
            try:
                self.call_tool("observe_scene")
            except AgentError as exc:
                return self._sort_failure(str(exc))
            suivi.mettre_a_jour(self._require_scene())
            if suivi.range(cible):
                record["status"] = "ok"  # seule la photo fait foi
            else:
                if record["status"] == "ok":
                    record["status"] = "échec : objet non vu sur le plateau après le dépôt"
                    self.last_error = f"{cible.depart.id} non vu sur {cible.plateau.id}"
                cible.echecs += 1

        # Verdict sur l'ensemble : scène de départ et tous les déplacements.
        self.scene_before = depart
        self.executed_plan = Plan(actions=list(executed.values())) if executed else None
        try:
            self.call_tool("verify_result")
        except AgentError as exc:
            return self._sort_failure(str(exc))
        assert self.result is not None
        restants = [cible.depart.id for cible in suivi.en_attente()]
        if self.result.success and not restants:
            self.result = self.result.model_copy(
                update={"attempts": self.attempts,
                        "explanation": f"{self.result.explanation} {self._moves_report()}"}
            )
            return self.result
        reason = self.result.last_error or f"objet(s) non rangé(s) : {', '.join(restants)}"
        abandoned = [c.depart.id for c in suivi.en_attente() if c.echecs >= self.max_attempts]
        if abandoned:
            reason = f"{reason}. Abandonné(s) après {self.max_attempts} essais : {', '.join(abandoned)}"
        if unreachable:
            reason = f"{reason}. Non planifiable(s) : {'; '.join(unreachable)}"
        return self._sort_failure(reason)

    def _moves_report(self) -> str:
        if not self.moves:
            if self.result is not None and self.result.success:
                return "Aucun déplacement : la scène était déjà rangée."
            return "Aucun déplacement effectué."
        lines = [
            f"{m['step']}. {m['object']} → {m['destination']}"
            + ("" if m["status"] == "ok" else f" ({m['status']})")
            for m in self.moves
        ]
        return "Déplacements : " + " ; ".join(lines) + "."

    def _sort_failure(self, reason: str) -> MissionResult:
        result = self._failure(reason)
        self.result = result.model_copy(
            update={"explanation": f"{result.explanation} {self._moves_report()}"}
        )
        return self.result

    def _failure(self, reason: str) -> MissionResult:
        self.last_error = reason
        self.result = MissionResult(
            status="failure",
            attempts=self.attempts,
            last_error=reason,
            explanation=f"Échec après {self.attempts} tentative(s) : {reason}",
        )
        return self.result

    def run_agent(
        self,
        phrase: str,
        model: ToolCallingModel | None = None,
        max_steps: int = 12,
    ) -> MissionResult:
        """Mission pilotée par le modèle : il n'a que les six outils, jamais la sandbox."""
        driver = model or FallbackToolModel(self)
        self._reset_mission()
        try:
            instruction = self._read_consigne(phrase)
        except ObservationError as exc:
            return self._failure(str(exc))

        history: list[dict[str, Any]] = [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": phrase},
        ]
        if instruction.clarification_needed:
            self.call_tool("ask_clarification", {"question": instruction.clarification_needed})
            assert self.result is not None
            return self.result

        for index in range(max_steps + 1):
            verifie = self.result is not None and self.result.success
            if index == max_steps and not verifie:
                break
            try:
                # Après un succès, le modèle peut conclure sans disposer d'un ordre robot.
                decision = driver.next_step(history, [] if verifie else TOOL_SCHEMAS)
            except Exception as exc:
                if not verifie:
                    self.last_error = f"modèle illisible : {exc}"
                break
            texte = decision if isinstance(decision, str) else decision.content
            if texte.strip():
                self.messages.append({"index": len(self.messages), "text": texte})
            if isinstance(decision, str) or verifie:
                break
            call_id = f"call-{len(history)}"
            history.append(
                {
                    "role": "assistant",
                    "content": decision.content,
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {
                                "name": decision.name,
                                "arguments": json.dumps(decision.arguments, ensure_ascii=False),
                            },
                        }
                    ],
                }
            )
            try:
                outcome = self.call_tool(decision.name, decision.arguments)
                history.append(
                    {
                        "role": "tool",
                        "name": decision.name,
                        "tool_call_id": call_id,
                        "content": str(outcome),
                    }
                )
            except (ReachRefused, GraspError) as exc:
                self.attempts = max(1, self.attempts)
                return self._failure(str(exc))
            except AgentError as exc:
                history.append(
                    {
                        "role": "tool",
                        "name": decision.name,
                        "tool_call_id": call_id,
                        "content": f"refusé : {exc}",
                    }
                )
                if isinstance(exc, ObservationError):
                    self.last_error = str(exc)
                if decision.name in MOTION_TOOLS:
                    self._recover_after_failure()

        if self.result is None:
            reason = self.last_error or "aucun verdict reçu du vérificateur"
            self.result = MissionResult(
                status="failure",
                attempts=self.attempts,
                last_error=reason,
                explanation=f"Mission non vérifiée après {self.attempts} tentative(s) : {reason}",
            )
        return self.result

    def _recover_after_failure(self) -> None:
        """Après un mouvement refusé ou un échec du contrôleur : nouvelle observation, nouveau plan."""
        if self.attempts == 0:
            self.attempts = 1
        if self.attempts >= self.max_attempts:
            return
        self.attempts += 1
        self.plan = None
        self.plan_id = None
        try:
            self.call_tool("observe_scene")
        except ObservationError as exc:
            self.last_error = str(exc)


class FallbackToolModel:
    """Repli sans service Oreus : enchaîne les outils dans l'ordre de la mission.

    La compréhension reste ``parse_instruction`` appelée sans modèle ; le reste
    de la boucle est déterministe. L'architecture ne change pas quand Oreus arrive.
    """

    SCRIPT = ("detect_objects", "move_robot", "verify_result")

    def __init__(self, agent: Agent):
        self._agent = agent

    def next_step(self, history: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ToolCall | str:
        called = {entry.name for entry in self._agent.journal}
        for name in self.SCRIPT:
            if name not in called:
                return ToolCall(name=name)
        return ""


# --- aide -----------------------------------------------------------------------


def _scene_summary(scene: Scene) -> dict[str, Any]:
    """Ce que le modèle a le droit de voir sur la scène : des faits, pas d'image."""
    return {
        "objects": [
            {
                "id": obj.id,
                "type": obj.type,
                "color": obj.color,
                "size": obj.size,
                "position": obj.position.model_dump() if obj.position else None,
            }
            for obj in scene.objects
        ],
        "platforms": [
            {
                "id": tray.id,
                "color": tray.color,
                "position": tray.position.model_dump() if tray.position else None,
            }
            for tray in scene.platforms
        ],
    }


def _plan_key(plan: Plan) -> str:
    """Identifiant stable d'un plan, pour le référencer sans le recopier."""
    parts = [f"{a.object_id}>{a.destination_id or 'pick'}" for a in plan.actions]
    return "plan-" + "-".join(parts)


def process_instruction(phrase: str, agent: Agent) -> MissionResult:
    """Mission déterministe sur un agent déjà câblé (vision, vérificateur, client)."""
    return agent.process_instruction(phrase)


def run_agent(
    phrase: str,
    agent: Agent,
    model: ToolCallingModel | None = None,
    max_steps: int = 12,
) -> MissionResult:
    """Mission pilotée par un modèle à appels d'outils (Oreus ou repli)."""
    return agent.run_agent(phrase, model=model, max_steps=max_steps)

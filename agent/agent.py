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
from datetime import datetime, timezone
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from agent.memory import ConversationMemory
from agent.models import Instruction, MissionResult, Plan, Scene, SceneObject
from agent.nlp_parser import (
    InstructionParseError,
    LanguageModel,
    detect_ambiguity,
    parse_instruction,
)
from agent.perception import ResultVerifier, SceneObserver
from agent.planner import (
    PlanningError,
    build_plan,
    is_on,
    next_action,
    pending_moves,
    plan_move,
    replan,
    to_controller_steps,
    validate_plan,
)
from config.settings import GRIPPER_GRASP, GRIPPER_OPEN, MAX_ATTEMPTS, SAME_OBJECT_RADIUS
from robot.robot_api import SandboxClient, SandboxError
from robot.robot_controller import clear_view, execute_plan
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
ask_clarification et n'agis pas."""


class AgentError(RuntimeError):
    """La mission ne peut pas continuer (consigne incomprise, cible manquante)."""


class ToolRefused(AgentError):
    """Appel d'outil refusé : outil inconnu, argument interdit ou plan invalide."""


class ObservationError(AgentError):
    """La scène n'a pas pu être lue : caméra injoignable ou image illisible."""


class ToolCall(BaseModel):
    """Décision du modèle : un appel d'outil."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=dict)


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
    ):
        self._api = api
        self._observer = observer
        self._verifier = verifier
        self.memory = memory or ConversationMemory()
        self.parser = parser
        self.max_attempts = max_attempts

        self.journal: list[ToolLog] = []
        self.scene: Scene | None = None
        self.instruction: Instruction | None = None
        self.plan: Plan | None = None
        self.plan_id: str | None = None
        self.result: MissionResult | None = None
        self.attempts = 0
        self.last_error: str | None = None
        # Déplacements d'un rangement, dans l'ordre : le compte-rendu de la mission.
        self.moves: list[dict[str, Any]] = []
        # Plans construits sur la scène courante : une nouvelle photo les périme.
        self._plans: dict[str, Plan] = {}
        self._arm_in_view = False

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

    def _clear_view(self) -> None:
        """Sort le bras de l'image. Un échec est journalisé, puis retenté avant la photo suivante.

        Appelé après un mouvement, jamais avant la première photo : une consigne
        ambiguë ne doit provoquer aucun mouvement.
        """
        try:
            clear_view(self._api)
        except _CONTROLLER_ERRORS as exc:
            self._log("clear_view", {}, error=f"échec du contrôleur, vue non dégagée : {exc}")
        else:
            self._arm_in_view = False

    def _detect_objects(self) -> dict[str, Any]:
        """Résumé des objets et plateaux. Le modèle ne reçoit pas d'image."""
        return _scene_summary(self._require_scene())

    def _move_robot(self, plan_id: str | None = None) -> dict[str, Any]:
        """Exécute le plan du planificateur. Le modèle ne fournit pas de trajectoire."""
        scene = self._require_scene()
        try:
            resolved = self._resolve_plan(plan_id)
            steps = to_controller_steps(resolved, scene)
        except PlanningError as exc:
            # Un plan refusé n'a encore rien envoyé : rien à arrêter.
            raise AgentError(f"plan refusé : {exc}") from exc
        # Dès le premier ordre, la photo ne décrit plus la scène.
        self.scene = None
        self._arm_in_view = True
        try:
            trace = execute_plan(self._api, steps)
        except _CONTROLLER_ERRORS as exc:
            emergency_stop(self._api)
            self._clear_view()
            self.last_error = str(exc)
            raise AgentError(f"échec du contrôleur : {exc}") from exc
        if steps[-1]["type"] == "place":  # après une saisie seule, l'objet reste en place
            self._clear_view()
        return {"executed": len(steps), "steps": [entry["action"] for entry in trace]}

    def _control_gripper(self, state: str) -> dict[str, Any]:
        """Ouvre ou ferme la pince. Un état, jamais un angle."""
        if state not in GRIPPER_STATES:
            raise ToolRefused(
                f"état de pince refusé : {state!r}. Seuls {list(GRIPPER_STATES)} sont "
                "acceptés, aucun angle ni degré."
            )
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
        self.call_tool("observe_scene")
        self.result = self._verifier.verify(self.instruction, self._require_scene())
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

    def _attempt(self) -> MissionResult:
        """Une tentative : plan validé sur la scène vue, exécution, vérification.

        La scène est celle de l'observation qui précède : la première consigne,
        puis une nouvelle observation avant chaque replan.
        """
        self.plan = None
        self.plan_id = None
        self.call_tool("move_robot")
        self.call_tool("verify_result")
        assert self.result is not None
        return self.result.model_copy(update={"attempts": self.attempts})

    def process_instruction(self, phrase: str) -> MissionResult:
        """Mission complète, sans modèle : consigne, observation, plan, exécution, vérification.

        Ambiguïté : ``ask_clarification`` et aucun mouvement. Échec : replan sur
        une nouvelle observation, ``max_attempts`` tentatives au maximum, puis un
        échec explicite.
        """
        self.result = None
        self.last_error = None
        self.attempts = 0
        self.moves = []
        try:
            instruction = self._read_consigne(phrase)
        except ObservationError as exc:
            return self._failure(str(exc))

        if instruction.clarification_needed:
            self.call_tool("ask_clarification", {"question": instruction.clarification_needed})
            assert self.result is not None
            return self.result

        if instruction.action == "sort_objects":
            return self._run_sort(instruction)

        while True:
            self.attempts += 1
            try:
                verdict = self._attempt()
                if verdict.success:
                    self.result = verdict
                    return verdict
                self.last_error = verdict.last_error or verdict.explanation
            except AgentError as exc:
                self.last_error = str(exc)

            if self.attempts >= self.max_attempts:
                break
            try:
                self.call_tool("observe_scene")
                self.plan = replan(instruction, self.scene, self.attempts)
                self.plan_id = _plan_key(self.plan)
                self._plans[self.plan_id] = self.plan
            except (PlanningError, ObservationError) as exc:
                self.last_error = str(exc)

        return self._failure(self.last_error or "mission non menée à son terme")

    def _run_sort(self, instruction: Instruction) -> MissionResult:
        """Rangement (S3, S4) : un objet à la fois, nouvelle observation entre deux.

        À chaque tour : objets encore mal placés, puis le plus dégagé d'entre eux
        est déplacé. Un dépôt raté est retenté pour cet objet seul, au plus
        ``max_attempts`` fois, puis l'objet est abandonné sans bloquer les autres.
        Les identifiants dépendent de chaque photo : un objet est reconnu d'un
        tour à l'autre par sa couleur, sa taille et sa position.
        """
        failed: list[tuple[SceneObject, int]] = []
        unreachable: list[str] = []
        budget = None
        while True:
            try:
                scene = self._require_scene()
                pending = pending_moves(instruction, scene)
            except (ObservationError, PlanningError) as exc:
                return self._sort_failure(str(exc))
            if budget is None:
                # Garde-fou : chaque objet a droit à max_attempts essais.
                budget = max(1, len(pending)) * self.max_attempts
            if not pending:
                break
            objects = {obj.id: obj for obj in scene.objects}
            candidates = []
            unreachable = []
            for obj, tray in pending:
                if _failures(failed, obj) >= self.max_attempts:
                    continue
                try:
                    # Un objet caché ou hors de portée ne bloque pas les autres.
                    candidates.append(plan_move(obj, tray, scene))
                except (PlanningError, SafetyError) as exc:
                    unreachable.append(f"{obj.id} ({exc})")
            if not candidates or self.attempts >= budget:
                break

            action = next_action(Plan(actions=candidates), scene)
            obj = objects[action.object_id]
            before = _count_on(scene, obj, action.destination_id)
            self.attempts += 1
            self.plan = Plan(actions=[action])
            self.plan_id = _plan_key(self.plan)
            self._plans[self.plan_id] = self.plan
            record = {
                "step": self.attempts,
                "object": obj.id,
                "color": obj.color,
                "size": obj.size,
                "destination": action.destination_id,
                "status": "ok",
            }
            self.moves.append(record)
            try:
                self.call_tool("move_robot")
            except AgentError as exc:
                self.last_error = str(exc)
                record["status"] = f"échec : {exc}"
            try:
                self.call_tool("observe_scene")
            except AgentError as exc:
                return self._sort_failure(str(exc))
            if record["status"] == "ok" and _count_on(self.scene, obj, action.destination_id) <= before:
                record["status"] = "échec : objet non vu sur le plateau après le dépôt"
                self.last_error = f"{obj.id} non vu sur {action.destination_id}"
            if record["status"] != "ok":
                failed = _add_failure(failed, obj)

        try:
            self.call_tool("verify_result")
        except AgentError as exc:
            return self._sort_failure(str(exc))
        assert self.result is not None
        report = self._moves_report()
        if self.result.success:
            self.result = self.result.model_copy(
                update={"attempts": self.attempts, "explanation": f"{self.result.explanation} {report}"}
            )
            return self.result
        abandoned = [obj.id for obj, count in failed if count >= self.max_attempts]
        reason = self.result.last_error or self.result.explanation
        if abandoned:
            reason = f"{reason} Abandonné(s) après {self.max_attempts} essais : {', '.join(abandoned)}."
        if unreachable:
            reason = f"{reason} Non planifiable(s) : {'; '.join(unreachable)}."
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
        self.result = None
        self.last_error = None
        self.attempts = 0
        self.moves = []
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

        for _ in range(max_steps):
            try:
                decision = driver.next_step(history, TOOL_SCHEMAS)
            except Exception as exc:
                self.last_error = f"modèle illisible : {exc}"
                break
            if isinstance(decision, str):
                history.append({"role": "assistant", "content": decision})
                break
            call_id = f"call-{len(history)}"
            history.append(
                {
                    "role": "assistant",
                    "content": "",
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
                if decision.name == "verify_result" and self.result is not None and self.result.success:
                    break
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
        status = self._agent.result.status if self._agent.result else "sans verdict"
        return f"Mission terminée : {status}."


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


def _same_object(a: SceneObject, b: SceneObject) -> bool:
    """Même objet d'une photo à l'autre : type, couleur, taille, et presque même place."""
    if (a.type, a.color, a.size) != (b.type, b.color, b.size):
        return False
    if a.position is None or b.position is None:
        return a.id == b.id
    return (
        (a.position.x - b.position.x) ** 2 + (a.position.y - b.position.y) ** 2
    ) ** 0.5 <= SAME_OBJECT_RADIUS


def _failures(failed: list[tuple[SceneObject, int]], obj: SceneObject) -> int:
    return next((count for seen, count in failed if _same_object(seen, obj)), 0)


def _add_failure(failed: list[tuple[SceneObject, int]], obj: SceneObject) -> list[tuple[SceneObject, int]]:
    count = _failures(failed, obj)
    kept = [(seen, n) for seen, n in failed if not _same_object(seen, obj)]
    return kept + [(obj, count + 1)]


def _count_on(scene: Scene | None, like: SceneObject, tray_id: str | None) -> int:
    """Objets du même type, de la même couleur et de la même taille posés sur ce plateau."""
    if scene is None or tray_id is None:
        return 0
    tray = next((t for t in scene.platforms if t.id == tray_id), None)
    if tray is None:
        return 0
    return sum(
        1
        for obj in scene.objects
        if (obj.type, obj.color, obj.size) == (like.type, like.color, like.size) and is_on(obj, tray)
    )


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

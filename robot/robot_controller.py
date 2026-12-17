"""Contrôleur pick and place (issue #6).

Transforme un plan en primitives robot déjà bornées : chaque cible passe par
les garde-fous de robot.safety avant d'atteindre le client HTTP de l'issue #3.

Séquences de base :
- execute_pick  : approche -> ouverture pince -> descente -> fermeture pince -> remontée
- execute_place : approche -> descente -> ouverture pince -> repli sûr
- clear_view    : repli sûr -> rotation de la base, hors du champ de la caméra

Sur tout échec (Mouvement MoveIt failed, timeout, robot injoignable), le
contrôleur appelle stop() et remonte l'erreur : le plan s'arrête là plutôt
que d'enchaîner la commande suivante.
"""

from __future__ import annotations

from contextlib import nullcontext
from functools import partial
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from config.settings import (
    APPROACH_Z,
    GRASP_Z_LARGE,
    GRASP_Z_SMALL,
    GRIPPER_GRASP,
    GRIPPER_OPEN,
    MAX_PLAN_STEPS,
    OBSERVE_PAN_DEG,
    PLACE_Z,
    SAFE_POSE,
)
from robot.robot_api import NotReadyError, SandboxClient, SandboxError
from robot.safety import SafetyError, check_limits, check_workspace, emergency_stop

# Erreurs qui coupent le plan : transport, MoveIt, robot occupé, timeout.
_PLAN_BLOCKING = (SandboxError, NotReadyError, TimeoutError)

# Types d'étapes acceptées par execute_plan.
STEP_TYPES = ("home", "approach", "lower", "lift", "close", "open", "pick", "place", "move_joints")

Step = Union[Dict[str, Any], object]


def _field(obj: Any, name: str, default: Any = None) -> Any:
    """Lit un champ sur un dict ou sur un objet (contrats Pydantic de #2)."""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _xyz(step: Any, default_z: Optional[float] = None) -> Tuple[float, float, float]:
    """Extrait (x, y, z) d'une étape, sous forme x/y/z ou pose=[x,y,z]."""
    pose = _field(step, "pose")
    if pose is not None:
        try:
            x, y, z = (float(v) for v in pose)
        except (TypeError, ValueError) as exc:
            raise SafetyError(f"pose invalide : {pose!r}") from exc
    else:
        try:
            x = float(_field(step, "x"))
            y = float(_field(step, "y"))
        except (TypeError, ValueError) as exc:
            raise SafetyError(f"étape sans coordonnées x/y : {step!r}") from exc
        z = _field(step, "z", default_z)
        if z is None:
            raise SafetyError("étape sans z et sans altitude par défaut")
        z = float(z)
    return check_workspace(x, y, z)


def _move(api: SandboxClient, x: float, y: float, z: float) -> None:
    """Une cible = un move_pose, garde-fou appliqué avant l'envoi."""
    check_workspace(x, y, z)
    api.move_pose(x=x, y=y, z=z)


def _gripper(api: SandboxClient, value: float) -> None:
    api.move_gripper(gripper=value)


def _run(api: SandboxClient, trace, observer, action, *args) -> Dict[str, Any]:
    """Exécute et publie une primitive, puis arrête le robot en cas de panne."""
    try:
        with observer(trace) if observer is not None else nullcontext():
            action(*args)
    except _PLAN_BLOCKING:
        emergency_stop(api)
        raise
    return trace


# --- séquences de base ------------------------------------------------------


def execute_pick(
    api: SandboxClient,
    x: float,
    y: float,
    z: Optional[float] = None,
    size: str = "small",
    approach_z: float = APPROACH_Z,
    *,
    observer=None,
) -> List[Dict[str, Any]]:
    """Saisit un objet en (x, y).

    z explicite force l'altitude de saisie ; sinon elle dépend de la taille
    du cube (GRASP_Z_SMALL / GRASP_Z_LARGE de la config). Le robot s'arrête
    immobile entre chaque phase (wait_until_idle du client #3).
    """
    if z is None:
        if size == "small":
            z = GRASP_Z_SMALL
        elif size == "large":
            z = GRASP_Z_LARGE
        else:
            raise SafetyError(f"taille d'objet inconnue : {size!r} (small ou large)")
    trace: List[Dict[str, Any]] = []

    def step(name: str, detail: str, action, *args) -> None:
        trace.append(_run(api, {"action": name, "detail": detail}, observer, action, *args))

    step("approach", f"({x:.3f}, {y:.3f}, {approach_z:.3f})", _move, api, x, y, approach_z)
    # La pince peut être fermée : valeur par défaut, ou saisie interrompue.
    step("open", f"pince {GRIPPER_OPEN:.1f}°", _gripper, api, GRIPPER_OPEN)
    step("lower", f"({x:.3f}, {y:.3f}, {z:.3f})", _move, api, x, y, z)
    step("close", f"pince {GRIPPER_GRASP:.1f}°", _gripper, api, GRIPPER_GRASP)
    step("lift", f"({x:.3f}, {y:.3f}, {approach_z:.3f})", _move, api, x, y, approach_z)
    return trace


def execute_place(
    api: SandboxClient,
    x: float,
    y: float,
    z: Optional[float] = None,
    approach_z: float = APPROACH_Z,
    safe_pose: Sequence[float] = SAFE_POSE,
    *,
    observer=None,
) -> List[Dict[str, Any]]:
    """Dépose en (x, y) puis se replie vers la position de sécurité."""
    place_z = PLACE_Z if z is None else float(z)
    trace: List[Dict[str, Any]] = []

    def step(name: str, detail: str, action, *args) -> None:
        trace.append(_run(api, {"action": name, "detail": detail}, observer, action, *args))

    step("approach", f"({x:.3f}, {y:.3f}, {approach_z:.3f})", _move, api, x, y, approach_z)
    step("lower", f"({x:.3f}, {y:.3f}, {place_z:.3f})", _move, api, x, y, place_z)
    step("open", f"pince {GRIPPER_OPEN:.1f}°", _gripper, api, GRIPPER_OPEN)
    sx, sy, sz = (float(v) for v in safe_pose)
    step("retract", f"({sx:.3f}, {sy:.3f}, {sz:.3f})", _move, api, sx, sy, sz)
    return trace


def clear_view(api: SandboxClient, *, observer=None) -> None:
    """Sort le bras de l'image du dessus : il remonte, puis tourne sur le côté."""
    x, y, z = (float(v) for v in SAFE_POSE)
    _run(api, {"action": "retract", "detail": f"({x:.3f}, {y:.3f}, {z:.3f})"},
         observer, _move, api, x, y, z)
    check_limits({"shoulder_pan": OBSERVE_PAN_DEG})
    _run(api, {"action": "clear_view", "detail": {"shoulder_pan": OBSERVE_PAN_DEG}},
         observer, lambda: api.move_joints(shoulder_pan=OBSERVE_PAN_DEG))


# --- exécution d'un plan -----------------------------------------------------


def _dispatch(api: SandboxClient, step_obj: Step, observer) -> Dict[str, Any]:
    """Joue une étape du plan et renvoie sa trace."""
    kind = _field(step_obj, "type")
    if kind not in STEP_TYPES:
        raise SafetyError(f"type d'étape inconnue : {kind!r} (attendu : {list(STEP_TYPES)})")

    if kind in ("home", "approach", "lower", "lift"):
        if kind == "home":
            x, y, z = (float(v) for v in SAFE_POSE)
        else:
            x, y, z = _xyz(step_obj, default_z=None if kind == "lower" else APPROACH_Z)
        return _run(api, {"action": kind, "detail": f"({x:.3f}, {y:.3f}, {z:.3f})"},
                    observer, _move, api, x, y, z)

    if kind in ("close", "open"):
        value = float(_field(step_obj, "gripper", GRIPPER_GRASP if kind == "close" else GRIPPER_OPEN))
        return _run(api, {"action": kind, "detail": f"pince {value:.1f}°"}, observer, _gripper, api, value)

    if kind == "pick":
        x, y, _ = _xyz(step_obj, default_z=APPROACH_Z)
        z = _field(step_obj, "z")
        trace = execute_pick(
            api, x, y,
            z=None if z is None else float(z),
            size=_field(step_obj, "size", "small"),
            observer=observer,
        )
        return {"action": "pick", "detail": f"({x:.3f}, {y:.3f})", "steps": trace}

    if kind == "place":
        x, y, z = _xyz(step_obj, default_z=PLACE_Z)
        trace = execute_place(api, x, y, z=z, observer=observer)
        return {"action": "place", "detail": f"({x:.3f}, {y:.3f}, {z:.3f})", "steps": trace}

    # move_joints
    joints = _field(step_obj, "joints")
    if not joints:
        raise SafetyError("étape move_joints sans articulations")
    check_limits(dict(joints))
    # move_joints ne prend que des mots-clés (une articulation par argument).
    return _run(api, {"action": "move_joints", "detail": dict(joints)}, observer,
                lambda: api.move_joints(**{k: float(v) for k, v in joints.items()}))


def execute_plan(
    api: SandboxClient, plan: Union[Dict[str, Any], Sequence[Step]], *, observer=None,
) -> List[Dict[str, Any]]:
    """Joue un plan étape par étape, en s'arrêtant au premier échec.

    Accepte un dict {"steps": [...]} (contrat Plan de #2) ou une liste
    d'étapes (dicts ou objets à attributs x/y/z/type). Vérifie le nombre
    d'étapes contre MAX_PLAN_STEPS avant d'envoyer quoi que ce soit.
    """
    steps = _field(plan, "steps", plan)
    if not isinstance(steps, (list, tuple)):
        raise SafetyError(f"plan invalide : attendu une liste d'étapes, reçu {type(plan).__name__}")
    if len(steps) > MAX_PLAN_STEPS:
        raise SafetyError(
            f"plan trop long : {len(steps)} étapes, maximum {MAX_PLAN_STEPS}"
        )

    trace: List[Dict[str, Any]] = []
    for index, step_obj in enumerate(steps):
        entry = _dispatch(api, step_obj, partial(observer, index) if observer is not None else None)
        entry["step"] = index
        trace.append(entry)
    return trace

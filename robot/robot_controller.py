"""Contrôleur pick and place (issue #6).

Transforme un plan en primitives robot déjà bornées : chaque cible passe par
les garde-fous de robot.safety avant d'atteindre le client HTTP de l'issue #3.

Séquences de base :
- execute_pick  : approche, ouverture, descente, fermeture, contrôle éventuel, remontée
- execute_place : approche, descente, ouverture, remontée en mode joints, repli sûr
- clear_view    : repli sûr -> rotation de la base, hors du champ de la caméra

Sur tout échec (Mouvement MoveIt failed, timeout, robot injoignable), le
contrôleur appelle stop() et remonte l'erreur : le plan s'arrête là plutôt
que d'enchaîner la commande suivante.
"""

from __future__ import annotations

from contextlib import nullcontext
from functools import partial
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from config import settings
from config.settings import (
    APPROACH_Z,
    GRASP_STEP_M,
    GRASP_Z_LARGE,
    GRASP_Z_SMALL,
    GRIPPER_GRASP,
    GRIPPER_OPEN,
    GRIPPER_OPEN_LARGE,
    GRIPPER_OPEN_TOLERANCE,
    MAX_PLAN_STEPS,
    OBSERVE_PAN_DEG,
    PLACE_Z,
    SAFE_POSE,
)
from robot.kinematics import jaw_offset_for, vertical_path
from robot.robot_api import MotionFailedError, NotReadyError, SandboxClient, SandboxError
from robot.safety import SafetyError, check_limits, check_workspace, emergency_stop

# Erreurs qui coupent le plan : transport, MoveIt, robot occupé, timeout.
_PLAN_BLOCKING = (SandboxError, NotReadyError, TimeoutError)

# Types d'étapes acceptées par execute_plan.
STEP_TYPES = ("home", "approach", "lower", "lift", "close", "open", "pick", "place", "move_joints")

Step = Union[Dict[str, Any], object]


class GraspFailedError(RuntimeError):
    """Le contrôle a refusé la prise deux fois ; la pince a été rouverte."""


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


def _gripper(api: SandboxClient, value: float) -> Any:
    return api.move_gripper(gripper=value)


def _open_if_needed(api: SandboxClient, opening: float = GRIPPER_OPEN) -> Any:
    """Ouvre la pince, sauf si elle l'est déjà assez (≈ 7 s d'économie)."""
    angle = _read(api, "gripper_angle")
    if angle is not None and angle >= opening - GRIPPER_OPEN_TOLERANCE:
        return {"gripper": angle, "skipped": True}
    return _gripper(api, opening)


def _read(api: Any, name: str) -> Any:
    """Lecture facultative (``gripper_angle``, ``get_state``) : None si absente ou en panne."""
    reader = getattr(api, name, None)
    if reader is None:
        return None
    try:
        return reader()
    except Exception:  # noqa: BLE001 - une lecture ratée ne doit pas bloquer le geste
        return None


def _near_safe_pose(api: Any, tolerance_m: float = 0.02) -> bool:
    """Vrai si la pince est déjà à la pose de sécurité (repli inutile)."""
    state = _read(api, "get_state")
    try:
        pose = state["pose"]["data"]
        return all(abs(float(pose[k]) - float(v)) <= tolerance_m for k, v in zip("xyz", SAFE_POSE))
    except (TypeError, KeyError, ValueError):
        return False


def _joint_moves(api: SandboxClient, path: Sequence[dict[str, float]]) -> None:
    for joints in path:
        api.move_joints(**check_limits(joints))


def _run(api: SandboxClient, trace, observer, action, *args) -> Dict[str, Any]:
    """Exécute et publie une primitive, puis arrête le robot en cas de panne."""
    try:
        with observer(trace) if observer is not None else nullcontext():
            action(*args)
    except _PLAN_BLOCKING:
        emergency_stop(api)
        raise
    return trace


def _turned_path(x, y, approach_z, z, yaw_deg, offset, refused) -> list[dict[str, float]] | None:
    """Même descente, pince tournée d'un quart de tour environ. ``None`` si impossible."""
    try:
        return vertical_path(x, y, approach_z, z, yaw_deg=0.0 if yaw_deg is None else yaw_deg,
                             jaw_offset=offset, avoid_roll=refused[0]["wrist_roll"])
    except SafetyError:
        return None


def _way_up(api: Any, path: Sequence[dict[str, float]]) -> list[dict[str, float]]:
    """Points du trajet à remonter depuis l'endroit où la descente s'est arrêtée."""
    state = _read(api, "get_state")
    try:
        now = state["joints"]["data"]
        reached = min(range(len(path)), key=lambda i: sum(abs(now[k] - v) for k, v in path[i].items()))
    except (TypeError, KeyError):
        reached = len(path) - 1
    return list(path[max(reached - 1, 0)::-1])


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
    yaw_deg: float | None = None,
    grasp_check: Callable[[Any], str | None] | None = None,
) -> List[Dict[str, Any]]:
    """Saisit un objet en (x, y).

    z explicite force l'altitude de saisie ; sinon elle dépend de la taille
    du cube (GRASP_Z_SMALL / GRASP_Z_LARGE de la config). Les coordonnées
    visent les mâchoires en mode joints et le point piloté en mode pose.
    Si fourni, grasp_check reçoit la réponse de fermeture et renvoie la
    raison d'un échec ou None. Le contrôle a lieu à la hauteur de saisie.
    """
    if z is None:
        if size == "small":
            z = GRASP_Z_SMALL
        elif size == "large":
            z = GRASP_Z_LARGE
        else:
            raise SafetyError(f"taille d'objet inconnue : {size!r} (small ou large)")
    # Grand cube : ouverture plus large, et cible recentrée entre les doigts.
    opening = GRIPPER_OPEN_LARGE if size == "large" else GRIPPER_OPEN
    offset = jaw_offset_for(size)
    trace: List[Dict[str, Any]] = []

    def step(name: str, detail: str, action, *args) -> None:
        trace.append(_run(api, {"action": name, "detail": detail}, observer, action, *args))

    if settings.GRASP_MODE == "joints":
        path = vertical_path(x, y, approach_z, z, yaw_deg=yaw_deg, jaw_offset=offset)
        retry_z = approach_z + (z - approach_z) * (len(path) - 2) / (len(path) - 1)

        def travel(name, height, segment):
            step(name, f"({x:.3f}, {y:.3f}, {height:.3f})", _joint_moves, api, segment)

        approach, descent = path[:1], path[1:]
        retry_up, retry_down = path[-2:-1], path[-1:]
        ascent = path[-2::-1]
    else:
        for height in (approach_z, z):
            check_workspace(x, y, height)
        retry_z = min(approach_z, z + GRASP_STEP_M)

        def travel(name, height, segment):
            step(name, f"({x:.3f}, {y:.3f}, {height:.3f})", _move, api, x, y, height)

        approach = descent = retry_up = retry_down = ascent = None

    travel("approach", approach_z, approach)
    step("open", f"pince {opening:.1f}°", _open_if_needed, api, opening)
    try:
        travel("lower", z, descent)
    except MotionFailedError as exc:
        # Un refus de MoveIt ne dépend pas du hasard : refaire le même geste échoue
        # encore. Pince tournée, le même cube s'atteint (constaté le 18 décembre,
        # S9 seed 6115, grand cube à 5 cm d'une balle).
        turned = (_turned_path(x, y, approach_z, z, yaw_deg, offset, path)
                  if exc.status == "planning_failed" and settings.GRASP_MODE == "joints" else None)
        if turned is None:
            raise
        way_up, path = _way_up(api, path), turned
        retry_up, retry_down = path[-2:-1], path[-1:]
        ascent = path[-2::-1]
        travel("approach", approach_z, way_up + path[:1])
        travel("lower", z, path[1:])
    closure = None

    def close():
        nonlocal closure
        closure = _gripper(api, GRIPPER_GRASP)

    for attempt in range(2):
        step("close", f"pince {GRIPPER_GRASP:.1f}°", close)
        failure = grasp_check(closure) if grasp_check is not None else None
        if failure is None:
            travel("lift", approach_z, ascent)
            break
        step("open", f"pince {opening:.1f}°", _gripper, api, opening)
        if attempt:
            travel("retract", approach_z, ascent)
            raise GraspFailedError(failure)
        travel("approach", retry_z, retry_up)
        travel("lower", z, retry_down)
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

    sx, sy, sz = check_workspace(*(float(v) for v in safe_pose))
    if settings.GRASP_MODE == "joints":
        path = vertical_path(x, y, approach_z, place_z)
        step("approach", f"({x:.3f}, {y:.3f}, {approach_z:.3f})", _joint_moves, api, path[:1])
        step("lower", f"({x:.3f}, {y:.3f}, {place_z:.3f})", _joint_moves, api, path[1:])
    else:
        check_workspace(x, y, place_z)
        step("approach", f"({x:.3f}, {y:.3f}, {approach_z:.3f})", _move, api, x, y, approach_z)
        step("lower", f"({x:.3f}, {y:.3f}, {place_z:.3f})", _move, api, x, y, place_z)
    step("open", f"pince {GRIPPER_OPEN:.1f}°", _gripper, api, GRIPPER_OPEN)
    if settings.GRASP_MODE == "joints":
        step("lift", f"({x:.3f}, {y:.3f}, {approach_z:.3f})", _joint_moves, api, path[-2::-1])
    step("retract", f"({sx:.3f}, {sy:.3f}, {sz:.3f})", _move, api, sx, sy, sz)
    return trace


def clear_view(api: SandboxClient, *, observer=None) -> None:
    """Sort le bras de l'image du dessus : il remonte, puis tourne sur le côté."""
    x, y, z = (float(v) for v in SAFE_POSE)
    if not _near_safe_pose(api):  # déjà replié après un dépôt : ≈ 5 s d'économie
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
            yaw_deg=_field(step_obj, "yaw_deg"),
            grasp_check=_field(step_obj, "grasp_check"),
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

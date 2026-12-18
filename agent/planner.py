"""Planificateur déterministe (issue #9).

Reçoit l'objectif (``Instruction``) et la scène vue par la vision, choisit
les objets et les plateaux, et produit un ``Plan``. Aucun appel au LLM ici :
le modèle a déjà exprimé l'objectif, ce module décide quoi bouger et dans
quel ordre.

Les positions viennent toujours de la scène. Rien n'est écrit en dur : une
autre seed de scénario donne un autre plan.

``to_controller_steps`` traduit le plan dans le format de
``robot.robot_controller.execute_plan``. Le plan vise avec le bout des
mâchoires. En mode pose, le contrôleur reçoit le point piloté.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from agent.models import (
    PICK_AND_PLACE_STEPS,
    DestinationSelector,
    Instruction,
    ObjectSelector,
    Plan,
    PlanAction,
    PlanStep,
    Platform,
    Point,
    Rule,
    Scene,
    SceneObject,
    Waypoint,
)
from config import settings
from config.settings import (
    APPROACH_Z,
    DROP_CLEARANCE,
    DROP_SPACING,
    DROP_SPACING_LARGE,
    GRASP_Z_LARGE,
    GRASP_Z_SMALL,
    LEFT_IS_POSITIVE_Y,
    MAX_ATTEMPTS,
    MAX_PLAN_STEPS,
    PLACE_Z,
    SAFE_POSE,
    TIP_OFFSET_M,
    TOP_DOWN_MAX_RADIUS_M,
    TRAY_HALF_SIZE,
)
from robot.kinematics import forward, jaw_offset_for, vertical_path
from robot.safety import SafetyError, check_workspace

PICK_ONLY_STEPS: tuple[PlanStep, ...] = (
    "approach_object",
    "open_gripper",
    "grasp_object",
    "lift_object",
    "verify_result",
)

_CONTROLLER_STEPS_PER_ACTION = 2

# Écarts d'au plus 2 cm autour du centre du plateau, du plus petit au plus grand (mètres).
_DROP_NUDGES = sorted(
    ((i / 400, j / 400) for i in range(-8, 9) for j in range(-8, 9) if math.hypot(i, j) <= 8),
    key=lambda step: math.hypot(*step),
)

# Décalages des dépôts autour du centre d'un plateau, en multiples de DROP_SPACING.
_DROP_SLOTS = ((0, 0), (0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1))


class PlanningError(ValueError):
    """Le plan ne peut pas être construit ou ne passe pas la validation."""


class ReachError(PlanningError):
    """La cible ou sa trajectoire sort de la portée de saisie ou de dépôt."""


@dataclass(frozen=True)
class _Move:
    obj: SceneObject
    tray: Platform | None


# --- sélection ---------------------------------------------------------------


def select_object(
    selector: ObjectSelector,
    scene: Scene,
    exclude: set[str] | None = None,
) -> list[SceneObject]:
    """Objets désignés par le sélecteur, du plus à gauche au plus à droite.

    ``quantity="one"`` renvoie exactement un objet ou lève ``PlanningError``.
    """
    exclude = exclude or set()
    candidates = [
        obj
        for obj in scene.objects
        if obj.id not in exclude and _matches(obj, selector)
    ]
    if selector.spatial is not None:
        candidates = _apply_spatial(selector, candidates, scene)
    candidates = _left_to_right(candidates)

    if not candidates:
        raise PlanningError(f"aucun objet ne correspond à {_describe(selector)}")
    if selector.quantity == "one" and len(candidates) > 1:
        ids = ", ".join(obj.id for obj in candidates)
        raise PlanningError(f"{_describe(selector)} est ambigu : {ids}")
    return candidates


def select_platform(
    destination: DestinationSelector,
    scene: Scene,
    obj: SceneObject | None = None,
) -> Platform:
    """Plateau désigné : par couleur, par la couleur de l'objet, ou par côté."""
    if destination.relative_position is not None:
        trays = _left_to_right(list(scene.platforms))
        if not trays:
            raise PlanningError("aucun plateau dans la scène")
        return trays[0] if destination.relative_position == "left" else trays[-1]

    if destination.same_color_as_object:
        if obj is None or obj.color is None:
            raise PlanningError("la couleur de l'objet est inconnue")
        color = obj.color
    else:
        color = destination.color

    trays = [tray for tray in scene.platforms if tray.color == color]
    if not trays:
        raise PlanningError(f"aucun plateau {color}")
    if len(trays) > 1:
        raise PlanningError(f"plusieurs plateaux {color} : {[t.id for t in trays]}")
    return trays[0]


# --- plan --------------------------------------------------------------------


def build_plan(instruction: Instruction, scene: Scene) -> Plan:
    """Construit le plan d'une consigne sur la scène courante."""
    if instruction.clarification_needed:
        raise PlanningError(
            f"précision attendue avant toute action : {instruction.clarification_needed}"
        )

    if instruction.action == "pick_object":
        assert instruction.object is not None
        [obj] = select_object(instruction.object.model_copy(update={"quantity": "one"}), scene)
        _require_visible(obj)
        plan = Plan(actions=[_pick_action(obj)])
    elif instruction.action == "move_object":
        assert instruction.object is not None and instruction.destination is not None
        moves = [
            _Move(obj, select_platform(instruction.destination, scene, obj))
            for obj in select_object(instruction.object, scene)
        ]
        plan = _plan_from_moves(moves, scene, skip_placed=False)
    else:
        moves = _sort_moves(instruction.rules, instruction.exceptions, scene)
        plan = _plan_from_moves(moves, scene, skip_placed=True)

    validate_plan(plan, scene)
    return plan


def plan_move(obj: SceneObject, tray: Platform, scene: Scene) -> PlanAction:
    """Action pour un seul objet vers un plateau, validée et convertible pour le contrôleur.

    Lève PlanningError ou SafetyError si l'objet est caché ou hors de portée :
    l'appelant peut alors passer à l'objet suivant.
    """
    plan = _plan_from_moves([_Move(obj, tray)], scene, skip_placed=False)
    validate_plan(plan, scene)
    to_controller_steps(plan, scene)  # point piloté trop près de la base : SafetyError
    return plan.actions[0]


def clearance(obj: SceneObject, scene: Scene) -> float:
    """Distance horizontale au plus proche autre objet (mètres), infinie s'il est seul."""
    others = [other for other in scene.objects if other.id != obj.id and other.position is not None]
    if obj.position is None or not others:
        return math.inf
    return min(_distance(obj, other) for other in others)


def next_action(plan: Plan, scene: Scene) -> PlanAction:
    """Action à exécuter en premier : l'objet le plus dégagé, pour limiter les collisions.

    À dégagement égal, l'ordre du plan (exceptions d'abord) départage.
    """
    objects = {obj.id: obj for obj in scene.objects}
    return max(plan.actions, key=lambda action: clearance(objects[action.object_id], scene))


def validate_plan(plan: Plan, scene: Scene) -> Plan:
    """Refuse un plan qui vise un objet absent ou une cible hors volume."""
    objects = {obj.id: obj for obj in scene.objects}
    tray_ids = {tray.id for tray in scene.platforms}
    moved: set[str] = set()

    for action in plan.actions:
        if action.object_id not in objects:
            raise PlanningError(f"objet absent de la scène : {action.object_id}")
        if action.object_id in moved:
            raise PlanningError(f"objet déplacé deux fois : {action.object_id}")
        moved.add(action.object_id)
        if action.destination_id is not None and action.destination_id not in tray_ids:
            raise PlanningError(f"plateau absent de la scène : {action.destination_id}")
        grasp = _waypoint(action, "saisie")
        _check_reach(
            grasp.position, f"cube hors de portée ({action.object_id})",
            yaw_deg=objects[action.object_id].yaw_deg, size=_grasp_size(objects[action.object_id]),
        )
        if action.destination_id is not None:
            drop = _waypoint(action, "dépôt")
            _check_reach(drop.position, f"dépôt hors de portée ({action.destination_id})")
        for waypoint in action.waypoints:
            p = waypoint.position
            try:
                x, y = (p.x, p.y) if waypoint.label == "repli" else _driven_point(p.x, p.y)
                check_workspace(x, y, p.z)
            except SafetyError as exc:
                raise PlanningError(f"{action.object_id}, {waypoint.label} : {exc}") from exc

    steps = len(plan.actions) * _CONTROLLER_STEPS_PER_ACTION
    if steps > MAX_PLAN_STEPS:
        raise PlanningError(f"plan trop long : {steps} étapes, maximum {MAX_PLAN_STEPS}")
    return plan


def replan(instruction: Instruction, scene: Scene, attempt: int) -> Plan:
    """Recalcule le plan sur une nouvelle observation après un échec.

    ``attempt`` compte les tentatives déjà faites. Les objets déjà bien
    rangés sont sautés par ``build_plan``.
    """
    if attempt >= MAX_ATTEMPTS:
        raise PlanningError(f"abandon après {attempt} tentatives")
    return build_plan(instruction, scene)


def sort_assignments(instruction: Instruction, scene: Scene) -> list[tuple[SceneObject, Platform]]:
    """Plateau que les règles d'un tri donnent à chaque objet concerné de ``scene``.

    Les exceptions (« sauf le plus à droite ») se résolvent sur cette scène :
    le vérificateur (#10) l'appelle sur la scène de départ, pas sur la scène
    finale où les cubes ont bougé.
    """
    if instruction.action != "sort_objects":
        raise PlanningError("sort_assignments ne s'applique qu'à un tri")
    moves = _sort_moves(instruction.rules, instruction.exceptions, scene)
    return [(move.obj, move.tray) for move in moves if move.tray is not None]


def misplaced_objects(instruction: Instruction, scene: Scene) -> list[tuple[SceneObject, Platform]]:
    """Objets d'un tri qui ne sont pas encore sur le plateau que les règles leur donnent.

    Liste vide : la scène respecte les règles et les exceptions.
    """
    return [(obj, tray) for obj, tray in sort_assignments(instruction, scene) if not _is_on(obj, tray)]


def to_controller_steps(plan: Plan, scene: Scene) -> list[dict[str, Any]]:
    """Étapes ``pick`` / ``place`` attendues par ``execute_plan`` du contrôleur."""
    objects = {obj.id: obj for obj in scene.objects}
    steps: list[dict[str, Any]] = []
    for action in plan.actions:
        grasp = _waypoint(action, "saisie")
        x, y = _driven_point(grasp.position.x, grasp.position.y)
        obj = objects[action.object_id]
        pick = {"type": "pick", "x": x, "y": y, "z": grasp.position.z, "size": _grasp_size(obj)}
        if settings.GRASP_MODE == "joints" and obj.yaw_deg is not None:
            pick["yaw_deg"] = obj.yaw_deg
        steps.append(pick)
        if action.destination_id is not None:
            drop = _waypoint(action, "dépôt")
            x, y = _driven_point(drop.position.x, drop.position.y)
            steps.append(
                {
                    "type": "place",
                    "x": x,
                    "y": y,
                    "z": drop.position.z,
                }
            )
    return steps


# --- interne ------------------------------------------------------------------


def _matches(obj: SceneObject, selector: ObjectSelector) -> bool:
    if obj.type != selector.type:
        return False
    if selector.color is not None and obj.color != selector.color:
        return False
    if selector.size is not None and obj.size != selector.size:
        return False
    return True


def _apply_spatial(
    selector: ObjectSelector,
    candidates: list[SceneObject],
    scene: Scene,
) -> list[SceneObject]:
    spatial = selector.spatial
    assert spatial is not None
    located = [_require_position(obj) for obj in candidates]
    if not located:
        return []

    if spatial.relation in ("leftmost", "first"):
        return [_left_to_right(located)[0]]
    if spatial.relation in ("rightmost", "last"):
        return [_left_to_right(located)[-1]]

    assert spatial.reference is not None
    reference_selector = spatial.reference.model_copy(update={"quantity": "one"})
    [reference] = select_object(reference_selector, scene)
    _require_position(reference)
    located = [obj for obj in located if obj.id != reference.id]

    if spatial.relation == "closest_to":
        if not located:
            return []
        return [min(located, key=lambda obj: _distance(obj, reference))]

    if spatial.relation == "left_of":
        side = [obj for obj in located if _lateral(obj) > _lateral(reference)]
    else:
        side = [obj for obj in located if _lateral(obj) < _lateral(reference)]
    side.sort(key=lambda obj: abs(_lateral(obj) - _lateral(reference)))
    rank = spatial.rank or 1
    if len(side) < rank:
        raise PlanningError(
            f"seulement {len(side)} objet(s) du bon côté de {reference.id}, rang {rank} demandé"
        )
    return [side[rank - 1]]


def _sort_moves(
    rules: list[Rule],
    exceptions: list[Rule],
    scene: Scene,
) -> list[_Move]:
    moves: list[_Move] = []
    taken: set[str] = set()

    for rule in exceptions:
        selector = rule.object
        for obj in select_object(selector, scene, exclude=taken):
            moves.append(_Move(obj, select_platform(rule.destination, scene, obj)))
            taken.add(obj.id)

    for rule in rules:
        selector = rule.object.model_copy(update={"quantity": "all"})
        try:
            objects = select_object(selector, scene, exclude=taken)
        except PlanningError:
            continue
        for obj in objects:
            moves.append(_Move(obj, select_platform(rule.destination, scene, obj)))
            taken.add(obj.id)

    if not moves:
        raise PlanningError("aucun objet ne correspond aux règles de rangement")
    return moves


def _plan_from_moves(moves: list[_Move], scene: Scene, skip_placed: bool) -> Plan:
    todo = []
    for move in moves:
        assert move.tray is not None
        if skip_placed and _is_on(move.obj, move.tray):
            continue
        todo.append(move)
    if not todo:
        raise PlanningError("la scène est déjà rangée, aucune action nécessaire")
    for move in todo:
        _require_visible(move.obj)
        _require_visible(move.tray)

    moving = {move.obj.id for move in todo}
    occupied: dict[str, list[tuple[float, float]]] = {}
    for tray in scene.platforms:
        occupied[tray.id] = [
            _xy(obj)
            for obj in scene.objects
            if obj.id not in moving and _is_on(obj, tray)
        ]

    # Dès qu'un grand cube est sur le plateau, les dépôts y sont plus espacés.
    with_large = {
        tray.id for tray in scene.platforms
        if any(_grasp_size(obj) == "large" and obj.id not in moving and _is_on(obj, tray) for obj in scene.objects)
    }

    actions = []
    for move in todo:
        large = _grasp_size(move.obj) == "large" or move.tray.id in with_large
        drop = _drop_point(move.tray, occupied[move.tray.id], DROP_SPACING_LARGE if large else DROP_SPACING)
        occupied[move.tray.id].append(drop)
        if large:
            with_large.add(move.tray.id)
        actions.append(_move_action(move.obj, move.tray, drop))
    return Plan(actions=actions)


def _drop_point(tray: Platform, occupied: list[tuple[float, float]], spacing: float) -> tuple[float, float]:
    """Premier emplacement où la pince a la place de s'ouvrir, en partant du centre.

    Trop près d'un voisin, elle le pousse en lâchant, ou pousse le cube hors du
    plateau (constaté le 18 décembre, S9 seed 1). À défaut, l'emplacement libre
    le plus dégagé.

    Un petit écart autour du centre est essayé avant les emplacements fixes :
    ceux-ci sont à 1 cm du bord, où une balle a fini (S9 seed 918).
    """
    tx, ty = _xy(tray)
    for dx, dy in _DROP_NUDGES:
        slot = tx + dx, ty + dy
        if all(math.dist(slot, other) >= spacing + DROP_CLEARANCE for other in occupied):
            return slot
    free = []
    for dx, dy in _DROP_SLOTS:
        slot = tx + dx * spacing, ty + dy * spacing
        gap = min((math.dist(slot, other) for other in occupied), default=math.inf)
        if gap >= spacing + DROP_CLEARANCE:
            return slot
        if gap >= spacing * 0.9:
            free.append((gap, slot))
    if free:
        return max(free, key=lambda item: item[0])[1]
    raise PlanningError(f"{tray.id} est plein : plus d'emplacement libre")


def _pick_action(obj: SceneObject) -> PlanAction:
    x, y = _xy(obj)
    grasp_z = _grasp_z(obj)
    top = obj.position.z
    if settings.GRASP_MODE == "joints" and top is not None and grasp_z < top <= settings.PLACED_TOP_Z_MAX:
        # La pince inclinée recule vers la base entre sa pointe et le haut
        # du cube. Avancer la pointe pour centrer les doigts à cette hauteur.
        # Une balle se serre à mi-hauteur : c'est là qu'il faut être centré.
        height = top if obj.type == "cube" else max(grasp_z, (top + settings.TABLE_Z) / 2)
        try:
            path = vertical_path(x, y, APPROACH_Z, grasp_z, yaw_deg=obj.yaw_deg,
                                 jaw_offset=jaw_offset_for(_grasp_size(obj)))
        except SafetyError as exc:
            raise ReachError(f"cube hors de portée ({obj.id}) : {exc}") from exc
        _, rotation = forward(path[-1], jaw_offset=jaw_offset_for(_grasp_size(obj)))
        direction = rotation[:, 2]
        avance = (height - grasp_z) / -direction[2]
        x += float(avance * direction[0])
        y += float(avance * direction[1])
    return PlanAction(
        object_id=obj.id,
        steps=list(PICK_ONLY_STEPS),
        waypoints=[
            Waypoint(label=f"au-dessus de {obj.id}", position=Point(x=x, y=y, z=APPROACH_Z), gripper="open"),
            Waypoint(label="saisie", position=Point(x=x, y=y, z=grasp_z), gripper="closed"),
            Waypoint(label="remontée", position=Point(x=x, y=y, z=APPROACH_Z), gripper="closed"),
        ],
    )


def _move_action(obj: SceneObject, tray: Platform, drop: tuple[float, float]) -> PlanAction:
    pick = _pick_action(obj)
    tx, ty = drop
    sx, sy, sz = SAFE_POSE
    return PlanAction(
        object_id=obj.id,
        destination_id=tray.id,
        steps=list(PICK_AND_PLACE_STEPS),
        waypoints=[
            *pick.waypoints,
            Waypoint(label=f"au-dessus de {tray.id}", position=Point(x=tx, y=ty, z=APPROACH_Z), gripper="closed"),
            Waypoint(label="dépôt", position=Point(x=tx, y=ty, z=PLACE_Z), gripper="open"),
            Waypoint(label="repli", position=Point(x=sx, y=sy, z=sz), gripper="open"),
        ],
    )


def _waypoint(action: PlanAction, label: str) -> Waypoint:
    for waypoint in action.waypoints:
        if waypoint.label == label:
            return waypoint
    raise PlanningError(f"{action.object_id} : point de passage « {label} » manquant")


def _check_reach(point: Point, label: str, *, yaw_deg: float | None = None, size: str | None = None) -> None:
    radius = math.hypot(point.x, point.y)
    if not radius <= TOP_DOWN_MAX_RADIUS_M:
        raise ReachError(f"{label} : {radius * 100:.1f} cm, max {TOP_DOWN_MAX_RADIUS_M * 100:g} cm")
    if settings.GRASP_MODE == "joints":
        try:
            vertical_path(point.x, point.y, APPROACH_Z, point.z, yaw_deg=yaw_deg,
                          jaw_offset=jaw_offset_for(size))
        except SafetyError as exc:
            raise ReachError(f"{label} : {exc}") from exc


def _driven_point(x: float, y: float) -> tuple[float, float]:
    """Point à envoyer au bras pour que le bout des mâchoires arrive en (x, y).

    Le bout est ``TIP_OFFSET_M`` plus loin de la base que le point piloté, dans
    la direction du bras : même modèle que ``vision.calibration.fit_calibration``.
    """
    if settings.GRASP_MODE == "joints":
        return x, y
    reach = math.hypot(x, y)
    if reach <= TIP_OFFSET_M:
        raise SafetyError(f"cible trop proche de la base : {reach * 100:.1f} cm")
    scale = 1 - TIP_OFFSET_M / reach
    return x * scale, y * scale


def _grasp_size(obj: SceneObject) -> str:
    """Ouverture de pince à utiliser. La vision ne donne pas de taille aux balles : leur hauteur tranche.

    Constaté le 18 décembre, S9 seed 918 : grosse balle saisie avec l'ouverture
    des petits objets, pince bloquée après 5° et prise jugée ratée, balle en main.
    """
    if obj.type == "ball" and obj.position is not None and obj.position.z is not None:
        return "large" if settings.BALL_LARGE_TOP_Z <= obj.position.z <= settings.PLACED_TOP_Z_MAX else "small"
    return obj.size or "small"


def _grasp_z(obj: SceneObject) -> float:
    # Balle : doigts sous la mi-hauteur. À GRASP_Z_LARGE, leur bout touche l'équateur
    # et la chasse (constaté le 18 décembre, S9 seed 918 : partie à 20 cm).
    return GRASP_Z_LARGE if _grasp_size(obj) == "large" and obj.type != "ball" else GRASP_Z_SMALL


def _require_position(item: SceneObject | Platform) -> SceneObject | Platform:
    if item.position is None:
        raise PlanningError(f"{item.id} n'a pas de position : calibration manquante")
    return item


def _require_visible(item: SceneObject | Platform) -> None:
    """Refuse de viser un centre calculé sur un objet en partie caché."""
    if item.partial:
        raise PlanningError(f"{item.id} est en partie caché : dégager la vue puis observer à nouveau")


def _xy(item: SceneObject | Platform) -> tuple[float, float]:
    if item.position is None:
        raise PlanningError(f"{item.id} n'a pas de position : calibration manquante")
    return item.position.x, item.position.y


def _lateral(item: SceneObject | Platform) -> float:
    """Plus la valeur est grande, plus l'objet est à gauche."""
    _, y = _xy(item)
    return y if LEFT_IS_POSITIVE_Y else -y


def _left_to_right(items: list) -> list:
    return sorted((_require_position(item) for item in items), key=_lateral, reverse=True)


def _distance(a: SceneObject, b: SceneObject) -> float:
    ax, ay = _xy(a)
    bx, by = _xy(b)
    return math.hypot(ax - bx, ay - by)


def is_on(obj: SceneObject, tray: Platform) -> bool:
    """Objet posé sur ce plateau (vision si elle l'a vu, sinon distance)."""
    return _is_on(obj, tray)


def _is_on(obj: SceneObject, tray: Platform) -> bool:
    """Objet posé sur ce plateau : d'après la vision si elle l'a vu, sinon par distance."""
    if obj.on_tray is not None:
        return obj.on_tray == tray.id
    if obj.position is None or tray.position is None:
        return False
    ox, oy = _xy(obj)
    tx, ty = _xy(tray)
    return abs(ox - tx) <= TRAY_HALF_SIZE and abs(oy - ty) <= TRAY_HALF_SIZE


def _describe(selector: ObjectSelector) -> str:
    parts = [selector.type]
    if selector.size:
        parts.append(selector.size)
    if selector.color:
        parts.append(selector.color)
    return " ".join(parts)

"""Vérification par une nouvelle image (issues #11 et #12).

L'agent a déjà relancé l'observation. Ce module compare cette scène à la
consigne :

- dépôt (S1, S2) : le bon objet est-il sur le bon plateau ?
- tri (S3, S4) : chaque objet visé est-il sur le plateau de sa règle ?
"""

from __future__ import annotations

from agent.models import Instruction, MissionResult, Scene, SceneObject
from agent.planner import PlanningError, select_object, select_platform, sort_assignments
from config.settings import PLACED_TOP_Z_MAX, TRAY_HALF_SIZE


def verify_deposit(instruction: Instruction, scene: Scene) -> MissionResult:
    """Succès seulement si l'objet désigné est vu sur le plateau désigné."""
    if instruction.action != "move_object" or instruction.object is None or instruction.destination is None:
        return _failure("La vérification de dépôt ne s'applique qu'à un déplacement.")
    try:
        objects = select_object(instruction.object, scene)
        tray = select_platform(instruction.destination, scene, objects[0])
    except PlanningError as exc:
        return _failure(str(exc))
    for item in (*objects, tray):
        if item.partial:
            return _failure(f"{item.id} est en partie caché.")
    for obj in objects:
        if obj.position is not None and obj.position.z is not None and obj.position.z > PLACED_TOP_Z_MAX:
            return _failure(f"{obj.id} n'est pas posé : son dessus est à z={obj.position.z:.3f} m.")
    placed = [obj for obj in objects if _on_tray(obj, tray)]
    if len(placed) != len(objects):
        missing = ", ".join(obj.id for obj in objects if obj not in placed)
        return _failure(f"{missing} n'est pas sur {tray.id}.")
    names = ", ".join(obj.id for obj in placed)
    return MissionResult(
        status="success",
        attempts=1,
        explanation=f"{names} est sur {tray.id}, confirmé par une nouvelle observation.",
    )


def verify_sort(instruction: Instruction, scene: Scene) -> MissionResult:
    """Succès seulement si chaque objet visé par le tri est vu sur son plateau."""
    if instruction.action != "sort_objects":
        return _failure("La vérification de tri ne s'applique qu'à un rangement.", "Rangement")
    try:
        assignments = sort_assignments(instruction, scene)
    except PlanningError as exc:
        return _failure(str(exc), "Rangement")
    hidden = sorted({item.id for obj, tray in assignments for item in (obj, tray) if item.partial})
    if hidden:
        return _failure(f"{', '.join(hidden)} en partie caché(s).", "Rangement")
    misplaced = [
        f"{obj.id} n'est pas sur {tray.id}" for obj, tray in assignments if not _placed(obj, tray)
    ]
    if misplaced:
        return _failure("; ".join(misplaced) + ".", "Rangement")
    by_tray: dict[str, list[str]] = {}
    for obj, tray in assignments:
        by_tray.setdefault(tray.id, []).append(obj.id)
    summary = " ; ".join(f"{', '.join(ids)} sur {tray_id}" for tray_id, ids in by_tray.items())
    return MissionResult(
        status="success",
        attempts=1,
        explanation=f"Rangement confirmé par une nouvelle observation : {summary}.",
    )


def verify_mission(instruction: Instruction, scene: Scene) -> MissionResult:
    """Choisit la vérification adaptée à la consigne."""
    if instruction.action == "sort_objects":
        return verify_sort(instruction, scene)
    return verify_deposit(instruction, scene)


class MissionVerifier:
    """Vérificateur à injecter dans l'agent : dépôt ou tri selon la consigne."""

    def verify(self, instruction: Instruction, scene: Scene) -> MissionResult:
        return verify_mission(instruction, scene)


def _placed(obj: SceneObject, tray) -> bool:
    if obj.position is not None and obj.position.z is not None and obj.position.z > PLACED_TOP_Z_MAX:
        return False
    return _on_tray(obj, tray)


def _on_tray(obj: SceneObject, tray) -> bool:
    if obj.on_tray == tray.id:
        return True
    if obj.position is None or tray.position is None:
        return False
    return (
        abs(obj.position.x - tray.position.x) <= TRAY_HALF_SIZE
        and abs(obj.position.y - tray.position.y) <= TRAY_HALF_SIZE
    )


def _failure(reason: str, what: str = "Dépôt") -> MissionResult:
    return MissionResult(
        status="failure",
        attempts=1,
        last_error=reason,
        explanation=f"{what} non confirmé : {reason}",
    )

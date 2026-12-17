"""Vérification d'un dépôt par une nouvelle image (issue #11).

L'agent a déjà relancé l'observation. Ce module compare cette scène à la
consigne : le bon objet est-il sur le bon plateau ?
"""

from __future__ import annotations

from agent.models import Instruction, MissionResult, Scene, SceneObject
from agent.planner import PlanningError, select_object, select_platform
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


def _on_tray(obj: SceneObject, tray) -> bool:
    if obj.on_tray == tray.id:
        return True
    if obj.position is None or tray.position is None:
        return False
    return (
        abs(obj.position.x - tray.position.x) <= TRAY_HALF_SIZE
        and abs(obj.position.y - tray.position.y) <= TRAY_HALF_SIZE
    )


def _failure(reason: str) -> MissionResult:
    return MissionResult(
        status="failure",
        attempts=1,
        last_error=reason,
        explanation=f"Dépôt non confirmé : {reason}",
    )

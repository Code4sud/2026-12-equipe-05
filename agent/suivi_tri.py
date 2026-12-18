"""Suivi des objets d'un rangement, d'une photo à l'autre (issue #12).

Les identifiants de la vision sont renumérotés à chaque photo, et une règle
comme « sauf le bleu le plus à droite » désignerait un autre cube dès que le
premier a bougé. Les destinations sont donc fixées une fois, sur la scène de
départ, puis chaque objet est retrouvé par type, couleur, taille et position.
"""

from __future__ import annotations

from dataclasses import dataclass

from agent.models import Instruction, Plan, Platform, Scene, SceneObject
from agent.planner import PlanningError, is_on, sort_assignments
from config.settings import SAME_OBJECT_RADIUS
from verification import match_platform


@dataclass
class Cible:
    """Un objet suivi. ``depart`` garde l'identifiant de la première photo."""

    depart: SceneObject
    plateau: Platform | None  # plateau de la scène de départ ; None : hors des règles
    dernier: SceneObject  # dernière fois où il a été vu
    vu: SceneObject | None  # dans la photo courante
    au_depart: bool = True
    echecs: int = 0


class SuiviTri:
    def __init__(self, instruction: Instruction, scene: Scene):
        destinations = {obj.id: tray for obj, tray in sort_assignments(instruction, scene)}
        self._regles = instruction.model_copy(update={"exceptions": []})
        self.scene = scene
        self.cibles = [Cible(obj, destinations.get(obj.id), obj, obj) for obj in scene.objects]

    @classmethod
    def pour_plan(cls, plan: Plan, scene: Scene) -> SuiviTri:
        """Suit les objets d'un plan déjà choisi (« le plus près de… ») : aucune règle à réappliquer."""
        suivi = cls.__new__(cls)
        plateaux = {tray.id: tray for tray in scene.platforms}
        destinations = {a.object_id: plateaux.get(a.destination_id) for a in plan.actions}
        suivi._regles = None
        suivi.scene = scene
        suivi.cibles = [Cible(obj, destinations.get(obj.id), obj, obj) for obj in scene.objects]
        return suivi

    def mettre_a_jour(self, scene: Scene) -> None:
        """Retrouve chaque objet dans la nouvelle photo, les plus proches d'abord.

        Les objets immobiles se réclament eux-mêmes à distance quasi nulle :
        celui qui a bougé prend la place restante, même loin de son départ.
        """
        self.scene = scene
        libres = {obj.id: obj for obj in scene.objects}
        for cible in self.cibles:
            cible.vu = None
        for meme_taille in (True, False):
            paires = sorted(
                (
                    (_ecart(cible.dernier, obj), i, obj.id)
                    for i, cible in enumerate(self.cibles) if cible.vu is None
                    for obj in libres.values() if _compatible(cible.dernier, obj, meme_taille)
                ),
            )
            for _, i, obj_id in paires:
                if self.cibles[i].vu is None and obj_id in libres:
                    self.cibles[i].vu = self.cibles[i].dernier = libres.pop(obj_id)
        if not libres:
            return
        # Objet caché jusque-là, par le bras par exemple : la règle générale s'applique.
        try:
            destinations = {} if self._regles is None else {
                obj.id: tray for obj, tray in sort_assignments(self._regles, scene)}
        except PlanningError:
            destinations = {}
        self.cibles += [
            Cible(obj, destinations.get(obj.id), obj, obj, au_depart=False) for obj in libres.values()
        ]

    def plateau(self, cible: Cible) -> Platform | None:
        """Plateau de la cible dans la photo courante."""
        return None if cible.plateau is None else match_platform(cible.plateau, self.scene)

    def range(self, cible: Cible) -> bool:
        plateau = self.plateau(cible)
        return cible.vu is not None and plateau is not None and is_on(cible.vu, plateau)

    def en_attente(self) -> list[Cible]:
        return [c for c in self.cibles if c.plateau is not None and not self.range(c)]


def _ecart(a: SceneObject, b: SceneObject) -> float:
    if a.position is None or b.position is None:
        return 0.0 if a.id == b.id else float("inf")
    return ((a.position.x - b.position.x) ** 2 + (a.position.y - b.position.y) ** 2) ** 0.5


def _compatible(a: SceneObject, b: SceneObject, meme_taille: bool) -> bool:
    if (a.type, a.color) != (b.type, b.color):
        return False
    # Un cube en partie caché peut changer de taille apparente sans avoir bougé.
    return a.size == b.size if meme_taille else _ecart(a, b) <= SAME_OBJECT_RADIUS

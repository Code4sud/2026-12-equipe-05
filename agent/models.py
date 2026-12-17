"""Formats échangés entre les modules de l'agent.

Quatre contrats, partagés par la vision, l'agent, le contrôleur et le
vérificateur :

- ``Scene`` : ce que la vision a vu ;
- ``Instruction`` : l'objectif tiré de la consigne, sans aucune coordonnée ;
- ``Plan`` : les actions à exécuter, avec leurs points de passage ;
- ``MissionResult`` : le compte-rendu de la mission.

Positions en mètres, dans le repère ``base_link`` du robot.
Tous les modèles refusent les champs inconnus : un JSON du LLM qui
ajoute des coordonnées à la consigne est rejeté.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Color = Literal["red", "blue", "yellow"]
Size = Literal["small", "large"]
ObjectType = Literal["cube", "ball"]

PlanStep = Literal[
    "approach_object",
    "open_gripper",
    "grasp_object",
    "lift_object",
    "move_to_destination",
    "lower_object",
    "release_object",
    "verify_result",
]

PICK_AND_PLACE_STEPS: tuple[PlanStep, ...] = (
    "approach_object",
    "open_gripper",
    "grasp_object",
    "lift_object",
    "move_to_destination",
    "lower_object",
    "release_object",
    "verify_result",
)


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Scène ------------------------------------------------------------------


class Pixel(_Model):
    """Centre d'un objet dans l'image de la caméra du dessus."""

    u: int = Field(ge=0)
    v: int = Field(ge=0)


class Position(_Model):
    """Position en mètres dans ``base_link``. ``z`` est absent pour un plateau."""

    x: float
    y: float
    z: float | None = None


class SceneObject(_Model):
    """Cube ou balle détecté. ``position`` reste vide tant que la calibration manque.

    ``on_tray`` est l'identifiant du plateau sous l'objet, vu par la vision.
    ``partial`` signale un objet en partie caché : son centre n'est pas fiable.
    """

    id: str = Field(min_length=1)
    type: ObjectType
    color: Color | None = None
    size: Size | None = None
    pixel: Pixel | None = None
    position: Position | None = None
    on_tray: str | None = None
    partial: bool = False
    yaw_deg: float | None = Field(default=None, allow_inf_nan=False)


class Platform(_Model):
    """Plateau détecté. ``partial`` signale un bord caché : son centre est décalé."""

    id: str = Field(min_length=1)
    color: Color
    pixel: Pixel | None = None
    position: Position | None = None
    partial: bool = False


class Scene(_Model):
    objects: list[SceneObject] = Field(default_factory=list)
    platforms: list[Platform] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_ids(self) -> Scene:
        ids = [o.id for o in self.objects] + [p.id for p in self.platforms]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ValueError(f"identifiants en double dans la scène : {duplicates}")
        return self


# --- Consigne ---------------------------------------------------------------


class SpatialRelation(_Model):
    """Relation qui départage plusieurs objets candidats.

    Exemples :
    - « le plus près du cube jaune » : ``closest_to`` + ``reference`` jaune ;
    - « le troisième à gauche du dernier jaune » : ``left_of``, ``rank=3``,
      ``reference`` = jaune avec la relation ``last`` ;
    - « le bleu le plus à droite » : ``rightmost``.
    """

    relation: Literal[
        "closest_to",
        "left_of",
        "right_of",
        "leftmost",
        "rightmost",
        "first",
        "last",
    ]
    rank: int | None = Field(default=None, ge=1)
    reference: ObjectSelector | None = None

    @model_validator(mode="after")
    def _reference_when_relative(self) -> SpatialRelation:
        needs_reference = self.relation in ("closest_to", "left_of", "right_of")
        if needs_reference and self.reference is None:
            raise ValueError(f"la relation {self.relation} demande un objet de référence")
        if not needs_reference and self.reference is not None:
            raise ValueError(f"la relation {self.relation} ne prend pas de référence")
        return self


class ObjectSelector(_Model):
    """Désigne un ou plusieurs objets par leurs propriétés, jamais par position."""

    type: ObjectType = "cube"
    color: Color | None = None
    size: Size | None = None
    quantity: Literal["one", "all"] = "one"
    spatial: SpatialRelation | None = None


class DestinationSelector(_Model):
    """Désigne un plateau : par couleur, par la couleur de l'objet, ou par côté."""

    color: Color | None = None
    same_color_as_object: bool = False
    relative_position: Literal["left", "right"] | None = None

    @model_validator(mode="after")
    def _one_criterion(self) -> DestinationSelector:
        criteria = [
            self.color is not None,
            self.same_color_as_object,
            self.relative_position is not None,
        ]
        if sum(criteria) != 1:
            raise ValueError(
                "un plateau se désigne par exactement un critère : "
                "color, same_color_as_object ou relative_position"
            )
        return self


class Rule(_Model):
    """Une règle de rangement : tels objets vont sur tel plateau."""

    object: ObjectSelector
    destination: DestinationSelector


class Instruction(_Model):
    """Objectif structuré tiré de la consigne.

    - ``move_object`` : un objet vers un plateau (S1, S2) ;
    - ``pick_object`` : saisir l'objet désigné, sans dépôt (S5, S6) ;
    - ``sort_objects`` : appliquer ``rules`` puis ``exceptions`` (S3, S4, S7, S8).

    Si ``clarification_needed`` est rempli, aucune action ne doit être lancée.
    """

    action: Literal["move_object", "pick_object", "sort_objects"]
    object: ObjectSelector | None = None
    destination: DestinationSelector | None = None
    rules: list[Rule] = Field(default_factory=list)
    exceptions: list[Rule] = Field(default_factory=list)
    verification_required: bool = True
    clarification_needed: str | None = None

    @model_validator(mode="after")
    def _fields_match_action(self) -> Instruction:
        if self.clarification_needed is not None:
            if not self.clarification_needed.strip():
                raise ValueError("clarification_needed ne peut pas être vide")
            return self
        if self.action == "move_object":
            if self.object is None or self.destination is None:
                raise ValueError("move_object demande object et destination")
        elif self.action == "pick_object":
            if self.object is None:
                raise ValueError("pick_object demande object")
            if self.destination is not None:
                raise ValueError("pick_object ne prend pas de destination")
        elif self.action == "sort_objects":
            if not self.rules:
                raise ValueError("sort_objects demande au moins une règle")
            if self.object is not None or self.destination is not None:
                raise ValueError("sort_objects passe par rules, pas par object/destination")
        return self


# --- Plan -------------------------------------------------------------------


class Point(_Model):
    """Point de passage de la pointe de la pince, en mètres dans ``base_link``."""

    x: float
    y: float
    z: float


class Waypoint(_Model):
    label: str = Field(min_length=1)
    position: Point
    gripper: Literal["open", "closed"] | None = None


class PlanAction(_Model):
    """Déplacement d'un objet de la scène. ``destination_id`` est vide pour une simple saisie."""

    object_id: str = Field(min_length=1)
    destination_id: str | None = None
    steps: list[PlanStep] = Field(min_length=1)
    waypoints: list[Waypoint] = Field(default_factory=list)


class Plan(_Model):
    """Actions dans l'ordre d'exécution. Une action par objet déplacé."""

    actions: list[PlanAction] = Field(min_length=1)


# --- Résultat ---------------------------------------------------------------


class MissionResult(_Model):
    status: Literal["success", "failure", "clarification_needed"]
    attempts: int = Field(ge=0)
    last_error: str | None = None
    explanation: str = Field(min_length=1)
    clarification_question: str | None = None

    @model_validator(mode="after")
    def _status_consistency(self) -> MissionResult:
        if self.status == "clarification_needed":
            if not self.clarification_question:
                raise ValueError("clarification_needed demande clarification_question")
            if self.attempts != 0:
                raise ValueError("aucune tentative ne doit précéder une demande de précision")
        elif self.clarification_question is not None:
            raise ValueError("clarification_question réservé au statut clarification_needed")
        if self.status == "failure" and not self.last_error:
            raise ValueError("un échec doit porter last_error")
        return self

    @property
    def success(self) -> bool:
        return self.status == "success"


SpatialRelation.model_rebuild()

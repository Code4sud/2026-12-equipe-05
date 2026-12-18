"""Vérification du résultat d'une mission (issue #10).

Envoyer les commandes ne suffit pas : la mission n'est réussie que si une
nouvelle observation montre la scène demandée.

- ``verify_grasp`` : l'objet est dans la pince (caméra pince), ou il est vu
  plus haut qu'au départ (il suit la pince), ou, bras sorti de l'image, il a
  quitté la table. Un cube resté en place ou poussé à côté est un échec ;
- ``verify_placement`` : le cube choisi a quitté sa place, et il est posé
  (ni tenu, ni caché) sur le plateau visé ;
- ``verify_mission`` : verdict complet de la consigne. Pour un tri, les règles
  sont résolues sur la scène de départ, puis chaque cube concerné doit être
  retrouvé sur son plateau ;
- ``build_report`` : la phrase de compte-rendu, écrite à partir des faits
  relevés (objets vus, objet choisi, poses, seconde observation), jamais
  inventée.

Les identifiants de la vision changent d'une observation à l'autre
(``cube_blue_1`` est le cube bleu le plus à gauche de l'image). Un objet est
donc retrouvé par son type, sa couleur et sa taille, et un plateau par sa
couleur et sa position : les plateaux ne bougent pas.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np

from agent.models import (
    Instruction,
    MissionResult,
    Plan,
    PlanAction,
    Platform,
    Scene,
    SceneObject,
)
from agent.planner import PlanningError, select_object, select_platform, sort_assignments
from config.settings import PLACED_TOP_Z_MAX, TRAY_HALF_SIZE
from robot.robot_controller import clear_view
from vision.vision import decode_rgb, object_in_gripper

# --- Tolérances (mètres) ------------------------------------------------------

# Un objet vu à moins de cette distance de sa position de départ n'a pas bougé.
START_TOLERANCE_M = 0.025

# Dessus d'un objet vu au moins cette hauteur au-dessus de sa position de
# départ : l'objet a été soulevé, il suit la pince.
LIFT_MIN_M = 0.03

# Un plateau retrouvé à plus de cette distance de sa position précédente
# n'est pas le même plateau.
TRAY_MATCH_M = 0.05

_COLORS_FR = {"red": "rouge", "blue": "bleu", "yellow": "jaune"}
_SIZES_FR = {"small": "petit", "large": "grand"}
_TYPES_FR = {"cube": "cube", "ball": "balle"}


@dataclass
class Check:
    """Résultat d'un contrôle : verdict, raison lisible et faits relevés."""

    ok: bool
    reason: str
    facts: dict[str, Any] = field(default_factory=dict)

    @property
    def may_hold(self) -> bool:
        """La pince peut tenir un objet : faux seulement si sa caméra l'a vue vide."""
        return self.facts.get("gripper_camera", "inconnu") is not None

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "reason": self.reason, **self.facts}


# --- Saisie -------------------------------------------------------------------


def verify_grasp(
    target: SceneObject,
    after: Optional[Scene] = None,
    gripper_rgb: Optional[np.ndarray] = None,
    *,
    before: Optional[Scene] = None,
    view_clear: bool = False,
) -> Check:
    """L'objet ``target`` (vu dans ``before``, avant la saisie) est-il tenu par la pince ?

    Dans l'ordre :

    1. la caméra pince voit un objet de la couleur de la cible : prise réussie.
       Elle en voit un d'une autre couleur : mauvais objet, échec ;
    2. sur la vue du dessus ``after``, un objet de même type, couleur et taille
       est vu nettement plus haut qu'au départ : il suit la pince ;
    3. il est toujours à sa position de départ : la prise a raté ;
    4. il est ailleurs, toujours à hauteur de table : la pince l'a poussé ;
    5. il n'est plus sur la table : prise réussie, mais seulement si le bras
       est sorti de l'image (``view_clear``). Sinon le bras peut le cacher, et
       son absence ne prouve rien.

    Les objets identiques qui étaient déjà à leur place dans ``before`` ne
    sont jamais pris pour la cible.
    """
    facts: dict[str, Any] = {"object": target.id, "color": target.color}

    if gripper_rgb is not None:
        held, color = object_in_gripper(gripper_rgb)
        facts["gripper_camera"] = color if held else None
        if held and color == target.color:
            return Check(True, f"la caméra pince voit un objet {_fr_color(color)}", facts)
        if held:
            return Check(
                False,
                f"la caméra pince voit un objet {_fr_color(color)} au lieu de {_fr_color(target.color)}",
                facts,
            )

    if after is not None and target.position is not None:
        # Objets identiques à la cible, hors voisins déjà présents au même endroit.
        candidates = [
            obj
            for obj in after.objects
            if _same_kind(obj, target) and obj.position is not None and not _already_there(obj, target, before)
        ]
        near = [obj for obj in candidates if _distance(obj, target) <= START_TOLERANCE_M]
        lifted = [obj for obj in near if _height_gain(obj, target) >= LIFT_MIN_M]
        if lifted:
            gain = _height_gain(lifted[0], target)
            facts["lifted_by_m"] = round(gain, 3)
            return Check(True, f"{target.id} est vu {gain * 100:.1f} cm plus haut qu'au départ : il suit la pince", facts)
        if near:
            return Check(False, f"{target.id} est toujours à sa position de départ", facts)
        if before is not None:
            # Ici ``candidates`` ne contient que des cubes loin du départ. Sans
            # scène de départ, un cube identique ailleurs peut être un autre cube.
            pushed = [obj for obj in candidates if not _raised(obj)]
            if pushed:
                gap = _distance(pushed[0], target)
                facts["pushed_by_m"] = round(gap, 3)
                return Check(
                    False,
                    f"{target.id} a glissé de {gap * 100:.1f} cm sans quitter la table : la pince l'a poussé",
                    facts,
                )
            if candidates:
                return Check(True, f"{target.id} est vu soulevé au-dessus de la table : il suit la pince", facts)
        if not view_clear:
            return Check(
                False,
                f"{target.id} n'est plus vu à sa place, mais le bras peut le cacher : prise non confirmée",
                facts,
            )
        return Check(True, f"{target.id} a quitté la table, bras hors de l'image", facts)

    if gripper_rgb is not None:
        return Check(False, f"la caméra pince ne voit pas d'objet {_fr_color(target.color)}", facts)
    return Check(False, "aucune observation pour confirmer la prise", facts)


# --- Dépôt --------------------------------------------------------------------


def verify_placement(
    action: PlanAction,
    before: Scene,
    after: Scene,
    plan: Optional[Plan] = None,
) -> Check:
    """Le cube de ``action`` est-il posé sur le plateau visé dans la scène ``after`` ?

    Les objets identiques (même type, couleur, taille) envoyés sur le même
    plateau par ``plan`` sont comptés ensemble : deux petits cubes bleus
    déposés sur le plateau bleu demandent deux petits cubes bleus vus dessus.
    Un cube encore tenu (dessus au-delà de ``PLACED_TOP_Z_MAX``) ou en partie
    caché ne compte pas. Si un cube identique est resté à la place du cube
    choisi, c'est un autre qui a été déplacé : échec.
    """
    target = _object(before, action.object_id)
    dest = _platform(before, action.destination_id)
    if target is None:
        return Check(False, f"{action.object_id} est absent de la scène de départ")
    if dest is None:
        return Check(False, f"le plateau {action.destination_id} est absent de la scène de départ")
    return _placement(target, dest, before, after, plan)


def _placement(
    target: SceneObject,
    dest: Platform,
    before: Scene,
    after: Scene,
    plan: Optional[Plan],
) -> Check:
    facts: dict[str, Any] = {
        "object": target.id,
        "color": target.color,
        "size": target.size,
        "destination": dest.id,
        "destination_color": dest.color,
    }
    tray = match_platform(dest, after)
    if tray is None:
        return Check(False, f"le plateau {_fr_color(dest.color)} n'est plus visible", facts)
    if tray.partial:
        return Check(False, f"le plateau {_fr_color(tray.color)} est en partie caché", facts)

    group = [target.id]
    if plan is not None:
        group = [
            other.object_id
            for other in plan.actions
            if other.destination_id == dest.id
            and (moved := _object(before, other.object_id)) is not None
            and _same_kind(moved, target)
        ] or [target.id]
    # Un cube du plan parti de ce plateau vers un autre n'a plus à y être (exception de S7).
    leaving = {a.object_id for a in plan.actions if a.destination_id != dest.id} if plan is not None else set()
    already = [
        obj
        for obj in before.objects
        if obj.id not in group and obj.id not in leaving and obj.id != target.id
        and _same_kind(obj, target) and is_on(obj, dest)
    ]
    expected = len(already) + len(set(group) | {target.id})

    on_tray = [obj for obj in after.objects if _same_kind(obj, target) and is_on(obj, tray)]
    placed = [obj for obj in on_tray if not obj.partial and not _raised(obj)]
    facts["seen_on_tray"] = [obj.id for obj in placed]
    kind = _describe(target)
    if len(placed) >= expected:
        stayed = _left_behind(target, dest, before, after)
        if stayed is not None:
            return Check(
                False,
                f"{target.id} est toujours à sa position de départ : c'est un autre {kind} qui a été déplacé",
                facts,
            )
        landed = placed[-1]
        if landed.position is not None:
            facts["final_position"] = {"x": landed.position.x, "y": landed.position.y}
        return Check(True, f"{kind} vu sur le plateau {_fr_color(tray.color)}", facts)

    raised = [obj for obj in on_tray if _raised(obj)]
    if raised:
        assert raised[0].position is not None and raised[0].position.z is not None
        return Check(
            False,
            f"{kind} au-dessus du plateau {_fr_color(tray.color)} mais pas posé : "
            f"son dessus est à z={raised[0].position.z:.3f} m",
            facts,
        )
    if any(obj.partial for obj in on_tray):
        return Check(False, f"{kind} en partie caché sur le plateau {_fr_color(tray.color)}", facts)

    reason = f"{kind} absent du plateau {_fr_color(tray.color)}"
    others = [obj for obj in after.objects if _same_kind(obj, target) and not is_on(obj, tray)]
    if others and tray.position is not None:
        nearest = min((o for o in others if o.position is not None), key=lambda o: _distance(o, tray), default=None)
        if nearest is not None:
            gap = _distance(nearest, tray)
            facts["nearest_gap_m"] = round(gap, 3)
            reason += f" : le plus proche est à {gap * 100:.1f} cm de son centre"
    return Check(False, reason, facts)


def _left_behind(target: SceneObject, dest: Platform, before: Scene, after: Scene) -> Optional[SceneObject]:
    """Cube identique vu à la place de départ de ``target``, hors du plateau : le cube choisi n'a pas bougé."""
    if target.position is None or is_on(target, dest):
        return None
    return next(
        (
            obj
            for obj in after.objects
            if _same_kind(obj, target)
            and obj.position is not None
            and _distance(obj, target) <= START_TOLERANCE_M
            and not is_on(obj, dest)
            and not _already_there(obj, target, before)
        ),
        None,
    )


# --- Mission ------------------------------------------------------------------


def verify_mission(
    instruction: Instruction,
    after: Scene,
    before: Optional[Scene] = None,
    plan: Optional[Plan] = None,
    gripper_rgb: Optional[np.ndarray] = None,
    view_clear: bool = True,
) -> tuple[MissionResult, dict[str, Any]]:
    """Verdict de la consigne sur la seconde observation ``after``.

    ``before`` et ``plan`` sont la scène et le plan de la tentative : ils
    disent quel objet a été choisi et où il devait aller. ``view_clear`` :
    le bras était hors de l'image pour ``after``. Renvoie le verdict et les
    faits qui ont servi à l'écrire.
    """
    checks: list[Check] = []

    if instruction.clarification_needed:
        checks.append(Check(False, "une précision est attendue : aucune action à vérifier"))
    elif instruction.action == "pick_object":
        checks.extend(_check_selection(instruction, before, plan))
        checks.extend(_check_pick(after, before, plan, gripper_rgb, view_clear))
    elif instruction.action == "move_object":
        checks.extend(_check_move(instruction, after, before, plan))
    else:
        checks.extend(_check_sort(instruction, after, before, plan))

    success = bool(checks) and all(check.ok for check in checks)
    facts = {
        "action": instruction.action,
        "seen": _inventory(before or after),
        "chosen": _chosen(plan, before) if plan is not None and before is not None else [],
        "second_observation": _inventory(after),
        "checks": [check.to_dict() for check in checks],
        "success": success,
    }
    explanation = build_report(facts)
    if success:
        return MissionResult(status="success", attempts=1, explanation=explanation), facts
    failed = next((check.reason for check in checks if not check.ok), "aucun contrôle n'a pu être fait")
    return (
        MissionResult(status="failure", attempts=1, last_error=failed, explanation=explanation),
        facts,
    )


def _check_selection(
    instruction: Instruction, before: Optional[Scene], plan: Optional[Plan],
) -> list[Check]:
    """S5 et S6 : l'objet choisi est bien celui que désigne la relation, mesures à l'appui.

    Les distances sont prises entre centres, en mètres dans ``base_link``.
    """
    selector = instruction.object
    if before is None or plan is None or selector is None or selector.spatial is None:
        return []
    spatial = selector.spatial
    facts: dict[str, Any] = {}
    try:
        [expected] = select_object(selector.model_copy(update={"quantity": "one"}), before)
        reference = None
        if spatial.reference is not None:
            [reference] = select_object(spatial.reference.model_copy(update={"quantity": "one"}), before)
    except PlanningError as exc:
        return [Check(False, f"choix de l'objet invérifiable : {exc}")]
    facts = {"expected": expected.id, "chosen": [action.object_id for action in plan.actions]}
    if facts["chosen"] != [expected.id]:
        return [Check(False, f"mauvais objet choisi : {expected.id} était attendu", facts)]

    if spatial.relation == "closest_to" and reference is not None:
        others = sorted(
            _distance(obj, reference) for obj in before.objects
            if obj.id not in (expected.id, reference.id) and obj.position is not None
            and (obj.type, obj.color or None) == (expected.type, expected.color)
            and (selector.size is None or obj.size == selector.size)
        )
        facts["distance_m"] = round(_distance(expected, reference), 3)
        reason = f"{expected.id} est le plus près de {reference.id} : {facts['distance_m'] * 100:.1f} cm"
        if others:
            facts["next_distance_m"] = round(others[0], 3)
            reason += f", le suivant est à {others[0] * 100:.1f} cm"
    elif reference is not None:
        side = "gauche" if spatial.relation == "left_of" else "droite"
        reason = f"{expected.id} est au rang {spatial.rank or 1} à {side} de {reference.id}"
    else:
        reason = f"{expected.id} est bien l'objet désigné par sa position"
    return [Check(True, reason, facts)]


def _check_pick(
    after: Scene,
    before: Optional[Scene],
    plan: Optional[Plan],
    gripper_rgb: Optional[np.ndarray],
    view_clear: bool,
) -> list[Check]:
    if plan is None or before is None:
        return [Check(False, "pas de scène de départ : impossible de savoir quel objet devait être saisi")]
    checks = []
    for action in plan.actions:
        target = _object(before, action.object_id)
        if target is None:
            checks.append(Check(False, f"{action.object_id} est absent de la scène de départ"))
        else:
            checks.append(verify_grasp(target, after, gripper_rgb, before=before, view_clear=view_clear))
    return checks


def _check_move(
    instruction: Instruction,
    after: Scene,
    before: Optional[Scene],
    plan: Optional[Plan],
) -> list[Check]:
    if plan is not None and before is not None:
        return [verify_placement(action, before, after, plan) for action in plan.actions]

    # Sans plan : on relit la consigne sur la scène finale. Moins sûr (une
    # relation spatiale peut changer après le déplacement), mais toujours
    # fondé sur ce qui est vu.
    assert instruction.object is not None and instruction.destination is not None
    try:
        objects = select_object(instruction.object, after)
        tray = select_platform(instruction.destination, after, objects[0])
    except PlanningError as exc:
        return [Check(False, str(exc))]
    return [
        Check(
            is_on(obj, tray),
            f"{obj.id} {'est' if is_on(obj, tray) else 'n’est pas'} sur le plateau {_fr_color(tray.color)}",
            {"object": obj.id, "destination": tray.id},
        )
        for obj in objects
    ]


def _check_sort(
    instruction: Instruction,
    after: Scene,
    before: Optional[Scene] = None,
    plan: Optional[Plan] = None,
) -> list[Check]:
    if before is not None and plan is not None:
        # Règles et exceptions résolues sur la scène de départ : sur la scène
        # finale, « le plus à droite » peut désigner un autre cube.
        try:
            assigned = sort_assignments(instruction, before)
        except PlanningError as exc:
            return [Check(False, f"règles inapplicables sur la scène de départ : {exc}")]
        planned = {action.object_id for action in plan.actions}
        checks = [verify_placement(action, before, after, plan) for action in plan.actions]
        # Les cubes déjà rangés doivent l'être encore : un cube tombé, caché ou
        # resté dans la pince n'est plus vu sur son plateau.
        checks += [_placement(obj, tray, before, after, plan) for obj, tray in assigned if obj.id not in planned]
        outside = _outside_rules(before, after, {obj.id for obj, _ in assigned} | planned)
        return checks + ([outside] if checks and outside else [])

    # Sans scène de départ : règles réappliquées à la scène finale.
    try:
        assigned = sort_assignments(instruction, after)
    except PlanningError as exc:
        return [Check(False, f"règles inapplicables sur la scène finale : {exc}")]
    checks = []
    for obj, tray in assigned:
        if not is_on(obj, tray):
            checks.append(
                Check(False, f"{obj.id} n'est pas sur le plateau {_fr_color(tray.color)}", {"object": obj.id, "destination": tray.id})
            )
        elif obj.partial or tray.partial:
            checks.append(Check(False, f"{obj.id} ou le plateau {_fr_color(tray.color)} est en partie caché", {"object": obj.id}))
        elif _raised(obj):
            checks.append(Check(False, f"{obj.id} n'est pas posé sur le plateau {_fr_color(tray.color)}", {"object": obj.id}))
    return checks or [Check(True, "chaque objet concerné est sur le plateau que lui donnent les règles")]


def _outside_rules(before: Scene, after: Scene, concerned: set[str]) -> Optional[Check]:
    """Objets qu'aucune règle ne vise, les balles de S9 par exemple : dits, jamais comptés en échec."""
    left = [obj for obj in before.objects if obj.id not in concerned]
    if not left:
        return None
    moved = [
        obj.id for obj in left
        if obj.position is not None and not any(
            (other.type, other.color) == (obj.type, obj.color) and other.position is not None
            and _distance(other, obj) <= START_TOLERANCE_M
            for other in after.objects
        )
    ]
    reason = f"hors des règles, non déplacé(s) par l'agent : {', '.join(_describe(obj) for obj in left)}"
    if moved:
        reason += f" (plus vu(s) à leur place : {', '.join(moved)})"
    return Check(True, reason, {"outside_rules": [obj.id for obj in left], "shifted": moved})


# --- Compte-rendu -------------------------------------------------------------


def build_report(facts: dict[str, Any]) -> str:
    """Phrase de compte-rendu écrite uniquement à partir de ``facts``."""
    parts = [f"Vu : {_inventory_text(facts.get('seen') or {})}."]

    chosen = facts.get("chosen") or []
    for item in chosen:
        text = f"Choisi : {item['description']} ({item['object']})"
        if item.get("grasp"):
            text += f", saisi en {_xy_text(item['grasp'])}"
        if item.get("destination"):
            text += f", vers le plateau {_fr_color(item.get('destination_color'))} ({item['destination']})"
            if item.get("drop"):
                text += f", dépôt visé en {_xy_text(item['drop'])}"
        parts.append(text + ".")

    reasons = [check["reason"] for check in facts.get("checks") or []]
    if reasons:
        parts.append(f"Seconde observation : {' ; '.join(reasons)}.")
    parts.append(f"Résultat : {'succès' if facts.get('success') else 'échec'}.")
    return " ".join(parts)


def _inventory(scene: Scene) -> dict[str, Any]:
    return {
        "objects": [_describe(obj) for obj in scene.objects],
        "platforms": [_fr_color(tray.color) for tray in scene.platforms],
    }


def _inventory_text(inventory: dict[str, Any]) -> str:
    objects = inventory.get("objects") or []
    trays = inventory.get("platforms") or []
    text = _count(len(objects), "objet", "objets")
    if objects:
        text += f" ({', '.join(objects)})"
    text += f" et {_count(len(trays), 'plateau', 'plateaux')}"
    if trays:
        text += f" ({', '.join(trays)})"
    return text


def _chosen(plan: Plan, before: Scene) -> list[dict[str, Any]]:
    chosen = []
    for action in plan.actions:
        obj = _object(before, action.object_id)
        tray = _platform(before, action.destination_id) if action.destination_id else None
        waypoints = {wp.label: wp.position for wp in action.waypoints}
        item: dict[str, Any] = {
            "object": action.object_id,
            "description": _describe(obj) if obj else action.object_id,
            "color": obj.color if obj else None,
        }
        if "saisie" in waypoints:
            item["grasp"] = {"x": waypoints["saisie"].x, "y": waypoints["saisie"].y}
        if tray is not None:
            item["destination"] = tray.id
            item["destination_color"] = tray.color
        if "dépôt" in waypoints:
            item["drop"] = {"x": waypoints["dépôt"].x, "y": waypoints["dépôt"].y}
        chosen.append(item)
    return chosen


# --- Branchement sur l'agent --------------------------------------------------


class SceneVerifier:
    """``ResultVerifier`` de l'agent : ``verify_mission`` sur la seconde observation.

    ``api`` (facultatif) sert à lire la caméra pince pour une simple saisie.
    L'agent sort le bras de l'image avant chaque observation qui suit un
    mouvement (``view_clear``). ``last_facts`` garde les faits du dernier
    verdict pour l'interface.
    """

    def __init__(self, api: Any = None, view_clear: bool = True):
        self._api = api
        self._view_clear = view_clear
        self.calls = 0
        self.last_facts: dict[str, Any] | None = None

    def verify(
        self,
        instruction: Instruction,
        scene: Scene,
        *,
        before: Optional[Scene] = None,
        plan: Optional[Plan] = None,
    ) -> MissionResult:
        self.calls += 1
        gripper = _gripper_image(self._api) if instruction.action == "pick_object" else None
        result, self.last_facts = verify_mission(
            instruction, scene, before=before, plan=plan, gripper_rgb=gripper, view_clear=self._view_clear
        )
        return result


class GraspChecker:
    """Contrôle de prise appelé par l'agent entre la saisie et le dépôt.

    Caméra pince d'abord. Si elle ne confirme pas et qu'un ``observer`` est
    fourni, le bras sort de l'image (l'objet tenu avec lui), puis la vue du
    dessus départage : cube resté en place ou poussé, ou cube parti avec la
    pince. Le dépôt repart ensuite de cette position.
    """

    def __init__(self, api: Any, observer: Any = None):
        self._api = api
        self._observer = observer
        self.checks: list[Check] = []

    def __call__(self, action: PlanAction, before: Scene) -> Check:
        target = _object(before, action.object_id)
        if target is None:
            check = Check(False, f"{action.object_id} est absent de la scène de départ")
        else:
            gripper = _gripper_image(self._api)
            check = verify_grasp(target, gripper_rgb=gripper, before=before)
            if not check.ok and self._observer is not None and check.facts.get("gripper_camera") is None:
                check = self._top_view(target, before, gripper) or check
        self.checks.append(check)
        return check

    def before_lift(self, action: PlanAction, before: Scene, closure: Any) -> Check:
        """Contrôle immobile, à la hauteur de saisie.

        Une fermeture arrivée à sa consigne indique une pince vide même si
        la caméra voit le cube sur la table. À cette hauteur, la vue du
        dessus ne permet pas de confirmer que le cube accompagne la pince.
        """
        target = _object(before, action.object_id)
        if target is None:
            check = Check(False, f"{action.object_id} est absent de la scène de départ")
        elif isinstance(closure, dict) and "gripper" in closure and not closure.get("blocked"):
            check = Check(False, "la pince a atteint sa consigne de fermeture", {"gripper_camera": None})
        else:
            gripper = _gripper_image(self._api)
            check = verify_grasp(target, gripper_rgb=gripper, before=before)
        self.checks.append(check)
        return check

    def _top_view(self, target: SceneObject, before: Scene, gripper: Optional[np.ndarray]) -> Optional[Check]:
        """Vue du dessus, bras sorti de l'image si possible. ``None`` : pas d'image."""
        try:
            clear_view(self._api)
            view_clear = True
        except Exception:  # noqa: BLE001 - sans vue dégagée, l'absence du cube ne prouve rien
            view_clear = False
        try:
            after = self._observer.observe()
        except Exception:  # noqa: BLE001 - la vue du dessus n'est qu'un recours
            return None
        return verify_grasp(target, after, gripper, before=before, view_clear=view_clear)


def _gripper_image(api: Any) -> Optional[np.ndarray]:
    """Image de la caméra pince, ou ``None`` si elle ne peut pas être lue."""
    if api is None or not hasattr(api, "get_image"):
        return None
    try:
        return decode_rgb(api.get_image("gripper_rgb"))
    except Exception:  # noqa: BLE001 - une caméra muette n'est pas une preuve d'échec
        return None


# --- Appariement entre deux observations ---------------------------------------


def match_platform(tray: Platform, scene: Scene) -> Optional[Platform]:
    """Le même plateau dans une autre observation : même couleur, position la plus proche."""
    candidates = [other for other in scene.platforms if other.color == tray.color]
    if not candidates:
        return None
    if tray.position is None or any(other.position is None for other in candidates):
        same = [other for other in candidates if other.id == tray.id]
        if same:
            return same[0]
        return candidates[0] if len(candidates) == 1 else None
    best = min(candidates, key=lambda other: _distance(other, tray))
    return best if _distance(best, tray) <= TRAY_MATCH_M else None


def is_on(obj: SceneObject, tray: Platform) -> bool:
    """Centre de l'objet dans le plateau : d'après la vision, sinon par distance."""
    if obj.on_tray is not None:
        return obj.on_tray == tray.id
    if obj.position is None or tray.position is None:
        return False
    return (
        abs(obj.position.x - tray.position.x) <= TRAY_HALF_SIZE
        and abs(obj.position.y - tray.position.y) <= TRAY_HALF_SIZE
    )


def _same_kind(a: SceneObject, b: SceneObject) -> bool:
    if a.type != b.type or a.color != b.color:
        return False
    return a.size is None or b.size is None or a.size == b.size


def _raised(obj: SceneObject) -> bool:
    """Dessus de l'objet au-delà de ``PLACED_TOP_Z_MAX`` : il est encore tenu, pas posé."""
    return obj.position is not None and obj.position.z is not None and obj.position.z > PLACED_TOP_Z_MAX


def _already_there(obj: SceneObject, target: SceneObject, before: Optional[Scene]) -> bool:
    """``obj`` est un voisin identique à ``target``, déjà à cet endroit avant le mouvement.

    Un objet vu revient au cube de départ le plus proche : un cube soulevé
    juste au-dessus de sa place n'est pas pris pour son voisin à 2 cm.
    """
    if before is None or obj.position is None:
        return False
    own = _distance(obj, target) if target.position is not None else math.inf
    return any(
        other.id != target.id
        and other.position is not None
        and _same_kind(other, target)
        and _distance(other, obj) <= START_TOLERANCE_M
        and _distance(other, obj) < own
        for other in before.objects
    )


def _object(scene: Scene, object_id: Optional[str]) -> Optional[SceneObject]:
    return next((obj for obj in scene.objects if obj.id == object_id), None)


def _platform(scene: Scene, tray_id: Optional[str]) -> Optional[Platform]:
    return next((tray for tray in scene.platforms if tray.id == tray_id), None)


def _distance(a: SceneObject | Platform, b: SceneObject | Platform) -> float:
    assert a.position is not None and b.position is not None
    return math.hypot(a.position.x - b.position.x, a.position.y - b.position.y)


def _height_gain(seen: SceneObject, start: SceneObject) -> float:
    if seen.position is None or start.position is None:
        return 0.0
    if seen.position.z is None or start.position.z is None:
        return 0.0
    return seen.position.z - start.position.z


# --- Texte --------------------------------------------------------------------


def _fr_color(color: Optional[str]) -> str:
    return _COLORS_FR.get(color or "", color or "de couleur inconnue")


def _describe(obj: SceneObject) -> str:
    parts = []
    if obj.size:
        parts.append(_SIZES_FR[obj.size] if obj.type == "cube" else "")
    parts.append(_TYPES_FR[obj.type])
    if obj.color:
        color = _fr_color(obj.color)
        parts.append(color + "e" if obj.type == "ball" and color == "bleu" else color)
    return " ".join(part for part in parts if part)


def _count(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


def _xy_text(point: dict[str, float]) -> str:
    return f"({point['x']:.3f}, {point['y']:.3f}) m"

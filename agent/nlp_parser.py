"""Consigne en français vers un objectif structuré.

Deux chemins, qui produisent le même ``Instruction`` :

- ``parse_french`` comprend les phrases du défi sans réseau. C'est le
  chemin utilisé tant qu'aucun modèle n'est branché.
- ``parse_instruction`` interroge un modèle. Sa réponse doit être le JSON
  d'``Instruction``. Un JSON invalide est redemandé une fois, puis rejeté.
  Le modèle ne fournit jamais de coordonnées : ``Instruction`` les refuse.

``detect_ambiguity`` compare ensuite l'objectif à la scène réelle.
"""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Protocol

from pydantic import ValidationError

from agent.models import (
    DestinationSelector,
    Instruction,
    ObjectSelector,
    Rule,
    Scene,
    SceneObject,
    SpatialRelation,
)

_COLOR_FR = {
    "bleu": "blue",
    "bleue": "blue",
    "rouge": "red",
    "jaune": "yellow",
    "vert": "green",
    "verte": "green",
}
_COLOR_TO_FR = {"blue": "bleu", "red": "rouge", "yellow": "jaune"}
_SIZE_FR = {"grand": "large", "grande": "large", "petit": "small", "petite": "small"}
_SIZE_TO_FR = {"large": "grand", "small": "petit"}
_SIZE_FEM = {"large": "grande", "small": "petite"}
_COUNT_FR = {2: "deux", 3: "trois", 4: "quatre", 5: "cinq", 6: "six"}
_KNOWN_COLORS = {"blue", "red", "yellow"}

_SCHEMA_HINT = """
Réponds uniquement avec un JSON Instruction, sans coordonnées.
action: move_object (un objet vers un plateau), pick_object (saisir, sans plateau),
sort_objects (rules, et exceptions pour « sauf »).
object: type cube|ball, color red|blue|yellow, size small|large, quantity one|all,
spatial: closest_to | left_of | right_of | leftmost | rightmost | first | last,
avec reference pour closest_to, left_of et right_of, et rank pour « le troisième ».
destination: exactement un critère parmi color, same_color_as_object, relative_position left|right.
Si la consigne est impossible ou ambiguë, remplis clarification_needed et omets la cible.
""".strip()


class LanguageModel(Protocol):
    """Un modèle qui répond à un prompt. Aucun accès réseau n'est imposé ici."""

    def complete(self, prompt: str) -> str: ...


class InstructionParseError(ValueError):
    """Le modèle n'a pas produit un JSON d'Instruction valide, même après un second essai."""


def parse_instruction(
    phrase: str,
    model: LanguageModel | None = None,
) -> Instruction:
    """Transforme une consigne en objectif. Sans modèle, le parseur local est utilisé."""
    if model is None:
        return parse_french(phrase)
    last_error = ""
    for attempt in range(2):
        prompt = _prompt(phrase, last_error if attempt else None)
        raw = model.complete(prompt)
        try:
            return Instruction.model_validate(_load_json(raw))
        except (ValidationError, json.JSONDecodeError, ValueError) as exc:
            last_error = str(exc)
    raise InstructionParseError(
        f"JSON d'instruction invalide après 2 essais : {last_error}"
    )


def parse_french(phrase: str) -> Instruction:
    """Parseur déterministe des consignes du défi et des précisions courtes."""
    text = normalize(phrase)
    if not text:
        raise InstructionParseError("consigne vide")

    unknown = _unknown_color(text)
    if unknown:
        return Instruction(
            action="move_object",
            clarification_needed=f"Je ne vois pas de cube {unknown}.",
        )

    parsed = (
        _announced_rules(text)
        or _sort_by_size(text)
        or _sort_by_color(text)
        or _sort_with_exception(text)
        or _closest(text)
        or _ordinal_left(text)
        or _pick_or_move(text)
    )
    if parsed is None and (
        "selon les regles annoncees" in text or text.startswith("execute le rangement")
    ):
        return Instruction(
            action="sort_objects",
            clarification_needed="Quelles règles dois-je appliquer pour ranger les objets ?",
        )
    if parsed is None:
        raise InstructionParseError(f"consigne non reconnue : {phrase.strip()}")
    return parsed


def detect_ambiguity(instruction: Instruction, scene: Scene) -> Instruction:
    """Complète l'objectif avec une question si la scène ne le départage pas.

    Une couleur inconnue, sans objet désigné, est renvoyée telle quelle.
    Si l'objet est déjà désigné, la scène peut remplacer la question
    (lequel des deux cubes) ou la retirer une fois que tout est tranché.
    """
    if instruction.clarification_needed and instruction.object is None:
        return instruction

    if instruction.action in ("move_object", "pick_object"):
        found = _matching_objects(scene, instruction.object)
        selector = instruction.object
        assert selector is not None
        needs_one = selector.quantity == "one" and selector.spatial is None
        if not found:
            return _ask(instruction, _missing_object(selector))
        if needs_one and len(found) > 1:
            return _ask(instruction, _which_object(found, instruction.action))
        if instruction.action == "move_object":
            if instruction.destination is None:
                return instruction if instruction.clarification_needed else _ask(
                    instruction, "Où dois-je le déposer ?"
                )
            if not _matching_platforms(scene, instruction.destination, found):
                return _ask(instruction, _missing_platform(instruction.destination))
        if instruction.clarification_needed:
            return instruction.model_copy(update={"clarification_needed": None})
        return instruction

    for rule in instruction.exceptions:
        # « sauf le bleu le plus à droite » sans bleu visible : ne pas deviner.
        if not _matching_objects(scene, rule.object):
            return _ask(instruction, _missing_object(rule.object))
    conflict = _conflicting_rules(scene, instruction)
    if conflict:
        return _ask(instruction, conflict)

    for rule in (*instruction.rules, *instruction.exceptions):
        if rule.destination.same_color_as_object:
            missing = _color_without_platform(scene, rule.object)
            if missing:
                return _ask(
                    instruction,
                    f"Je ne vois pas de plateau {_COLOR_TO_FR[missing]}.",
                )
        elif not _matching_platforms(scene, rule.destination, []):
            return _ask(instruction, _missing_platform(rule.destination))
    return instruction


def _conflicting_rules(scene: Scene, instruction: Instruction) -> str | None:
    """Question si deux règles envoient le même objet sur deux plateaux différents."""
    if not scene.platforms:
        return None
    for obj in scene.objects:
        if any(obj in _matching_objects(scene, rule.object) for rule in instruction.exceptions):
            continue
        choices: list[str] = []
        for rule in instruction.rules:
            if obj not in _matching_objects(scene, rule.object):
                continue
            destination = rule.destination
            if destination.relative_position is not None:
                choice = "de gauche" if destination.relative_position == "left" else "de droite"
            else:
                color = obj.color if destination.same_color_as_object else destination.color
                choice = _COLOR_TO_FR.get(color or "", "de sa couleur")
            if choice not in choices:
                choices.append(choice)
        if len(choices) > 1:
            article = "la" if obj.type == "ball" else "le"
            return (
                f"Deux règles se contredisent pour {article} {_describe(obj)} : "
                f"plateau {' ou '.join(choices)} ?"
            )
    return None


def _ask(instruction: Instruction, question: str) -> Instruction:
    return instruction.model_copy(update={"clarification_needed": question})


def _matching_objects(scene: Scene, selector: ObjectSelector | None) -> list[SceneObject]:
    if selector is None:
        return []
    found = []
    for obj in scene.objects:
        if obj.type != selector.type:
            continue
        if selector.color is not None and obj.color != selector.color:
            continue
        if selector.size is not None and obj.size != selector.size:
            continue
        found.append(obj)
    return found


def _matching_platforms(scene: Scene, destination: DestinationSelector, objects: list[SceneObject]) -> bool:
    if destination.same_color_as_object:
        return all(
            any(p.color == obj.color for p in scene.platforms)
            for obj in objects
            if obj.color is not None
        )
    if destination.relative_position is not None:
        return len(scene.platforms) >= 1
    return any(p.color == destination.color for p in scene.platforms)


def _color_without_platform(scene: Scene, selector: ObjectSelector) -> str | None:
    colors = {
        obj.color
        for obj in _matching_objects(scene, selector)
        if obj.color is not None
    }
    present = {p.color for p in scene.platforms}
    for color in sorted(colors):
        if color not in present:
            return color
    return None


def _missing_object(selector: ObjectSelector) -> str:
    kind = "balle" if selector.type == "ball" else "cube"
    parts = [kind]
    if selector.size:
        parts.insert(0, _SIZE_TO_FR[selector.size])
    if selector.color:
        parts.append(_COLOR_TO_FR[selector.color])
    return f"Je ne vois aucun {' '.join(parts)}."


def _which_object(found: list[SceneObject], action: str) -> str:
    verb = "déplacer" if action == "move_object" else "prendre"
    balls = all(obj.type == "ball" for obj in found)
    which = "Laquelle" if balls else "Lequel"
    colors = {obj.color for obj in found}
    sizes = [obj.size for obj in found]
    same_kind = balls or all(obj.type == "cube" for obj in found)
    if same_kind and len(colors) == 1 and None not in colors and _distinct(sizes):
        kind = "balles" if balls else "cubes"
        count = _COUNT_FR.get(len(found), str(len(found)))
        article = "une" if balls else "un"
        ordered = sorted(sizes, key=lambda size: size != "small")
        details = " et ".join(f"{article} {_size_word(size, balls)}" for size in ordered)
        color = _COLOR_TO_FR[found[0].color] + "s"
        return f"J'ai vu {count} {kind} {color}, {details}. {which} dois-je {verb} ?"
    details = ", ".join(_describe(obj) for obj in found)
    return f"J'en vois plusieurs : {details}. {which} dois-je {verb} ?"


def _distinct(sizes: list[str | None]) -> bool:
    return None not in sizes and len(set(sizes)) == len(sizes)


def _size_word(size: str, feminine: bool) -> str:
    return _SIZE_FEM[size] if feminine else _SIZE_TO_FR[size]


def _describe(obj: SceneObject) -> str:
    words = []
    if obj.size:
        words.append(_size_word(obj.size, obj.type == "ball"))
    words.append("balle" if obj.type == "ball" else "cube")
    if obj.color:
        words.append(_COLOR_TO_FR[obj.color])
    return " ".join(words)


def _missing_platform(destination: DestinationSelector) -> str:
    if destination.color:
        return f"Je ne vois pas de plateau {_COLOR_TO_FR[destination.color]}."
    return "Je ne vois aucun plateau."


def _prompt(phrase: str, previous_error: str | None) -> str:
    retry = ""
    if previous_error:
        retry = f"\nTa réponse précédente a été refusée : {previous_error}\nRenvoie uniquement le JSON corrigé."
    return f"{_SCHEMA_HINT}\n\nConsigne : {phrase.strip()}{retry}"


def _load_json(raw: str) -> object:
    text = raw.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("aucun objet JSON dans la réponse")
    return json.loads(text[start : end + 1])


def normalize(phrase: str) -> str:
    text = unicodedata.normalize("NFD", phrase.lower())
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    text = text.replace("'", "'").replace("'", " ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _unknown_color(text: str) -> str | None:
    for word, color in _COLOR_FR.items():
        if color not in _KNOWN_COLORS and re.search(rf"\b{word}\b", text):
            return word
    return None


def _color(word: str | None) -> str | None:
    if word is None:
        return None
    color = _COLOR_FR.get(word)
    if color not in _KNOWN_COLORS:
        return None
    return color


def _size(word: str | None) -> str | None:
    if word is None:
        return None
    return _SIZE_FR.get(word)


_RULE = re.compile(
    r"\b(?:(?:tous |toutes )?les |chaque )"
    r"(?P<mots>(?:(?:petit|petite|grand|grande|cube|balle|objet|rouge|bleu|bleue|jaune)s? )+)"
    r"(?:(?:va|vont|ira|iront|doit aller|doivent aller) )?sur (?:(?:le|les|un) )?(?:plateaux? )?"
    r"(?:(?P<couleur>bleu|rouge|jaune)\b|de (?:la )?(?:meme|leur|sa) couleur\b|(?:de |a )?(?P<cote>gauche|droite)\b)"
)
# Un de ces mots hors d'une règle reconnue : la phrase dit plus que ce qui est compris.
_LEFTOVER = re.compile(r"\b(?:petit|grand|rouge|bleu|jaune)e?s?\b|\bsauf\b|\bsur\b")


def _announced_rules(text: str) -> Instruction | None:
    """Règles annoncées dans la consigne (S8, réponse de S9), dans n'importe quelle combinaison.

    « les cubes rouges sur le plateau bleu et les petits jaunes sur le rouge ».
    Une phrase comprise à moitié est refusée : rien n'est rangé de travers.
    """
    matches = list(_RULE.finditer(text))
    if not matches or _LEFTOVER.search(_RULE.sub(" ", text)):
        return None
    rules = []
    kinds = ["cube"]
    for match in matches:
        words = {word.rstrip("s") for word in match["mots"].split()}
        colors = {_color(word) for word in words if word in _COLOR_FR}
        sizes = {_size(word) for word in words if word in _SIZE_FR}
        if len(colors) > 1 or len(sizes) > 1:
            return None
        # « les grands cubes …, les petits … » : le type se reporte d'une règle à l'autre.
        if "objet" in words:
            kinds = ["cube", "ball"]
        elif "balle" in words:
            kinds = ["ball"]
        elif "cube" in words:
            kinds = ["cube"]
        if match["couleur"]:
            destination = DestinationSelector(color=_color(match["couleur"]))
        elif match["cote"]:
            destination = DestinationSelector(relative_position="left" if match["cote"] == "gauche" else "right")
        else:
            destination = DestinationSelector(same_color_as_object=True)
        rules += [
            Rule(
                object=ObjectSelector(
                    type=kind, quantity="all",
                    color=next(iter(colors), None), size=next(iter(sizes), None),
                ),
                destination=destination,
            )
            for kind in kinds
        ]
    return Instruction(action="sort_objects", rules=rules)


def _sort_by_color(text: str) -> Instruction | None:
    if "tous les cubes" in text and "meme couleur" in text:
        return Instruction(
            action="sort_objects",
            rules=[
                Rule(
                    object=ObjectSelector(quantity="all"),
                    destination=DestinationSelector(same_color_as_object=True),
                )
            ],
        )
    if "par couleur" in text and "sauf" not in text:
        size = "small" if "petits cubes" in text else "large" if "grands cubes" in text else None
        return Instruction(
            action="sort_objects",
            rules=[
                Rule(
                    object=ObjectSelector(size=size, quantity="all"),
                    destination=DestinationSelector(same_color_as_object=True),
                )
            ],
        )
    return None


def _sort_by_size(text: str) -> Instruction | None:
    match = re.search(
        r"grands cubes sur le plateau (bleu|rouge|jaune).*"
        r"petits sur (?:le plateau |le )?(bleu|rouge|jaune)",
        text,
    )
    if not match:
        return None
    return Instruction(
        action="sort_objects",
        rules=[
            Rule(
                object=ObjectSelector(size="large", quantity="all"),
                destination=DestinationSelector(color=_color(match.group(1))),
            ),
            Rule(
                object=ObjectSelector(size="small", quantity="all"),
                destination=DestinationSelector(color=_color(match.group(2))),
            ),
        ],
    )


def _sort_with_exception(text: str) -> Instruction | None:
    if "sauf" not in text or "petits cubes" not in text:
        return None
    match = re.search(
        r"sauf le (bleu|rouge|jaune) le plus a droite qui va sur le plateau (bleu|rouge|jaune)",
        text,
    )
    if not match:
        return None
    return Instruction(
        action="sort_objects",
        rules=[
            Rule(
                object=ObjectSelector(size="small", quantity="all"),
                destination=DestinationSelector(same_color_as_object=True),
            )
        ],
        exceptions=[
            Rule(
                object=ObjectSelector(
                    color=_color(match.group(1)),
                    size="small",
                    spatial=SpatialRelation(relation="rightmost"),
                ),
                destination=DestinationSelector(color=_color(match.group(2))),
            )
        ],
    )


def _closest(text: str) -> Instruction | None:
    match = re.search(
        r"(?:le plus pres|le plus proche) (?:du|de la) (?:(petit|petite|grand|grande) )?"
        r"(cube|balle) (bleue?|rouge|jaune)",
        text,
    )
    target = re.search(r"(?:(petit|grand) )?cube (bleu|rouge|jaune)", text)
    if not match or not target or target.start() > match.start():
        return None
    selector = ObjectSelector(
        color=_color(target.group(2)),
        size=_size(target.group(1)),
        spatial=SpatialRelation(
            relation="closest_to",
            reference=ObjectSelector(
                type="ball" if match.group(2) == "balle" else "cube",
                color=_color(match.group(3)), size=_size(match.group(1)),
            ),
        ),
    )
    tray = re.search(r"\bsur le plateau (bleu|rouge|jaune)", text[match.end():])
    if tray:
        return Instruction(action="move_object", object=selector,
                           destination=DestinationSelector(color=_color(tray.group(1))))
    if "plateau" in text[match.end():]:  # destination dite, mais pas comprise
        return None
    return Instruction(action="pick_object", object=selector)


def _ordinal_left(text: str) -> Instruction | None:
    ranks = {"premier": 1, "deuxieme": 2, "troisieme": 3, "quatrieme": 4}
    match = re.search(
        r"(premier|deuxieme|troisieme|quatrieme) cube (bleu|rouge|jaune) "
        r"a gauche du dernier (bleu|rouge|jaune)",
        text,
    )
    if not match:
        return None
    return Instruction(
        action="pick_object",
        object=ObjectSelector(
            color=_color(match.group(2)),
            spatial=SpatialRelation(
                relation="left_of",
                rank=ranks[match.group(1)],
                reference=ObjectSelector(
                    color=_color(match.group(3)),
                    spatial=SpatialRelation(relation="last"),
                ),
            ),
        ),
    )


def _pick_or_move(text: str) -> Instruction | None:
    size_word = r"(grand|grande|petit|petite)"
    color_word = r"(bleu|bleue|rouge|jaune)"
    described = re.search(
        rf"\b(?:le|la)\s+(?:({size_word})\s+)?(?:(?:cube|balle)\s+)?{color_word}",
        text,
    )
    if described is None or "cube" not in text and "balle" not in text:
        described = re.search(
            rf"\b(?:le|la)\s+({size_word})\s+(?:cube|balle)\s+{color_word}", text
        )
    if described is None:
        return None

    groups = [g for g in described.groups() if g]
    size = next((_size(g) for g in groups if g in _SIZE_FR), None)
    color = next((_color(g) for g in groups if g in _COLOR_FR), None)
    kind = "ball" if "balle" in text else "cube"
    selector = ObjectSelector(type=kind, color=color, size=size)

    if re.search(r"\bplus (?:pres|proche)", text):  # relation non comprise : ne pas l'oublier
        return None

    then_place = re.search(r"\b(?:pose|depose|mets|place|range)\b.*\bplateau\b", text)
    if re.search(r"\bprends?\b", text) and not then_place:
        return Instruction(action="pick_object", object=selector)

    if re.search(r"a (?:gauche|droite) du plateau", text):
        return Instruction(
            action="move_object",
            object=selector,
            clarification_needed="Je ne dépose que sur un plateau. Sur lequel dois-je le poser ?",
        )

    side = None
    if "de droite" in text or "a droite" in text:
        side = "right"
    elif "de gauche" in text or "a gauche" in text:
        side = "left"
    tray = re.search(r"plateau (bleu|rouge|jaune)", text)
    if side:
        destination = DestinationSelector(relative_position=side)
    elif tray:
        destination = DestinationSelector(color=_color(tray.group(1)))
    else:
        return Instruction(
            action="move_object",
            object=selector,
            clarification_needed="Où dois-je le déposer ?",
        )
    return Instruction(action="move_object", object=selector, destination=destination)


def decrire_instruction(instruction: Instruction) -> str:
    """Objectif lisible construit à partir des champs validés."""

    def objet(selecteur: ObjectSelector) -> str:
        balle = selecteur.type == "ball"
        pluriel = selecteur.quantity == "all"
        mots = ["les" if pluriel else ("la" if balle else "le")]
        if selecteur.size:
            mots.append(_size_word(selecteur.size, balle) + ("s" if pluriel else ""))
        mots.append(("balle" if balle else "cube") + ("s" if pluriel else ""))
        if selecteur.color:
            couleur = _COLOR_TO_FR[selecteur.color]
            mots.append(couleur + ("e" if balle and couleur == "bleu" else "") + ("s" if pluriel else ""))
        if relation := selecteur.spatial:
            libelle = {
                "closest_to": "le plus près de", "left_of": "à gauche de", "right_of": "à droite de",
                "leftmost": "le plus à gauche", "rightmost": "le plus à droite",
                "first": "en premier", "last": "en dernier",
            }[relation.relation]
            if relation.rank:
                libelle = f"(rang {relation.rank}) {libelle}"
            mots.append(libelle)
            if relation.reference:
                mots.append(objet(relation.reference))
        return " ".join(mots).replace("de le ", "du ").replace("de les ", "des ")

    def plateau(destination: DestinationSelector) -> str:
        if destination.color:
            return f"sur le plateau {_COLOR_TO_FR[destination.color]}"
        if destination.same_color_as_object:
            return "sur le plateau de même couleur"
        cote = "gauche" if destination.relative_position == "left" else "droite"
        return f"sur le plateau de {cote}"

    if instruction.action == "sort_objects" and instruction.rules:
        regles = [f"{objet(regle.object)} {plateau(regle.destination)}" for regle in instruction.rules]
        exceptions = [f"{objet(regle.object)} {plateau(regle.destination)}" for regle in instruction.exceptions]
        resume = "Ranger " + ", puis ".join(regles)
        if exceptions:
            resume += ", sauf " + ", ".join(exceptions)
        return resume + "."
    if instruction.object is None:
        return ""
    cible = objet(instruction.object)
    if instruction.action == "pick_object":
        return f"Saisir {cible}."
    if instruction.destination:
        return f"Déposer {cible} {plateau(instruction.destination)}."
    return f"Déplacer {cible}."

"""Mémoire de la conversation avec l'utilisateur.

Elle garde la consigne, la question posée et la réponse. Une précision
courte (« le grand », « le bleu ») complète l'objectif en attente au lieu
de le remplacer.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agent.models import DestinationSelector, Instruction, Scene
from agent.nlp_parser import (
    InstructionParseError,
    detect_ambiguity,
    normalize,
    parse_french,
)

_FOLLOWUP_SIZE = {"le grand": "large", "la grande": "large", "le petit": "small", "la petite": "small"}
_FOLLOWUP_COLOR = {"le bleu": "blue", "le rouge": "red", "le jaune": "yellow"}


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str = Field(pattern="^(user|agent)$")
    text: str = Field(min_length=1)


class ConversationMemory(BaseModel):
    model_config = ConfigDict(extra="forbid")

    turns: list[Turn] = Field(default_factory=list)
    pending: Instruction | None = None

    def add_user(self, text: str) -> None:
        self.turns.append(Turn(role="user", text=text.strip()))

    def add_agent(self, text: str) -> None:
        self.turns.append(Turn(role="agent", text=text.strip()))

    def remember(self, instruction: Instruction) -> None:
        """Retient l'objectif. Une question en attente bloque la suite."""
        if instruction.clarification_needed:
            self.pending = instruction
            self.add_agent(instruction.clarification_needed)
        else:
            self.pending = None

    @property
    def waiting_for_clarification(self) -> bool:
        return self.pending is not None and self.pending.clarification_needed is not None

    def resolve(self, followup: str, scene: Scene | None = None) -> Instruction:
        """Complète l'objectif en attente avec la réponse de l'utilisateur.

        « le grand » ou « le bleu » précise l'objet déjà désigné.
        Une phrase complète remplace la cible et la destination.
        Une réponse incomprise laisse la question en place.
        Avec la scène, la question est recalculée sur ce qui manque encore.
        """
        self.add_user(followup)
        resolved = self._resolve(followup)
        if scene is not None:
            resolved = detect_ambiguity(resolved, scene)
        return resolved

    def _resolve(self, followup: str) -> Instruction:
        if self.pending is None or self.pending.object is None:
            return parse_french(followup)

        key = normalize(followup)
        if key in _FOLLOWUP_SIZE:
            return self._complete(object={"size": _FOLLOWUP_SIZE[key]})
        if key in _FOLLOWUP_COLOR:
            return self._complete(object={"color": _FOLLOWUP_COLOR[key]})

        try:
            completed = parse_french(followup)
        except InstructionParseError:
            completed = None
        if completed is not None and completed.object is not None:
            return completed

        destination = _destination_followup(key)
        if destination is not None and self.pending.action == "move_object":
            return self._complete(destination=destination.model_dump())
        return self.pending

    def _complete(self, **changes: dict) -> Instruction:
        """Applique la précision et revalide. S'il manque encore quelque chose, la question reste."""
        assert self.pending is not None
        data = self.pending.model_dump()
        for field, values in changes.items():
            if field == "object":
                data["object"] = {**data["object"], **values}
            else:
                data[field] = values
        try:
            return Instruction.model_validate({**data, "clarification_needed": None})
        except ValidationError:
            if data["action"] == "move_object" and data["destination"] is None:
                data["clarification_needed"] = "Où dois-je le déposer ?"
            return Instruction.model_validate(data)


def _destination_followup(text: str) -> DestinationSelector | None:
    if "droite" in text:
        return DestinationSelector(relative_position="right")
    if "gauche" in text:
        return DestinationSelector(relative_position="left")
    for word, color in (("bleu", "blue"), ("rouge", "red"), ("jaune", "yellow")):
        if word in text:
            return DestinationSelector(color=color)
    return None

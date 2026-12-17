"""Mémoire de la conversation avec l'utilisateur.

Elle garde la consigne, la question posée et la réponse. Une précision
courte (« le grand », « le bleu ») complète l'objectif en attente au lieu
de le remplacer.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from agent.models import DestinationSelector, Instruction
from agent.nlp_parser import InstructionParseError, _normalize, parse_french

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

    def resolve(self, followup: str) -> Instruction:
        """Complète l'objectif en attente avec la réponse de l'utilisateur.

        « le grand » ou « le bleu » précise l'objet déjà désigné.
        Une phrase complète remplace la cible et la destination.
        """
        self.add_user(followup)
        if self.pending is None or self.pending.object is None:
            return parse_french(followup)

        key = _normalize(followup)
        update = self.pending.object.model_copy()
        if key in _FOLLOWUP_SIZE:
            update.size = _FOLLOWUP_SIZE[key]
            return self.pending.model_copy(
                update={"object": update, "clarification_needed": None}
            )
        if key in _FOLLOWUP_COLOR:
            update.color = _FOLLOWUP_COLOR[key]
            return self.pending.model_copy(
                update={"object": update, "clarification_needed": None}
            )

        try:
            completed = parse_french(followup)
        except InstructionParseError:
            completed = None
        if completed is not None and completed.object is not None:
            return completed

        destination = _destination_followup(key)
        if destination is not None and self.pending.action == "move_object":
            return self.pending.model_copy(
                update={"destination": destination, "clarification_needed": None}
            )
        return self.pending.model_copy(update={"clarification_needed": None})


def _destination_followup(text: str) -> DestinationSelector | None:
    if "droite" in text:
        return DestinationSelector(relative_position="right")
    if "gauche" in text:
        return DestinationSelector(relative_position="left")
    for word, color in (("bleu", "blue"), ("rouge", "red"), ("jaune", "yellow")):
        if word in text:
            return DestinationSelector(color=color)
    return None

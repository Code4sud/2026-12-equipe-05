"""Interfaces injectables de la vision (#4) et de la vérification (#10).

Ces deux modules ne sont pas encore sur ``main``. L'agent (#8) a besoin
d'eux pour tourner, donc seules leurs signatures sont posées ici :

- ``SceneObserver`` : renvoie une ``Scene`` remplie par la vision ;
- ``ResultVerifier`` : compare la scène finale à la consigne et rend un
  ``MissionResult``.

Rien n'est implémenté : l'agent reçoit l'objet par argument. Un test
injecte un faux observateur sur une scène fictive, la démo injectera la
vraie vision dès qu'elle existe.

``StaticSceneObserver`` sert uniquement aux tests et à la simulation : il
renvoie la scène qu'on lui donne, sans appeler la sandbox.
"""

from __future__ import annotations

from typing import Protocol

from agent.models import Instruction, MissionResult, Scene


class SceneObserver(Protocol):
    """Ce que la vision fournit : une scène lue sur les caméras."""

    def observe(self) -> Scene: ...


class ResultVerifier(Protocol):
    """Ce que le vérificateur fournit : un verdict confronté à la consigne."""

    def verify(self, instruction: Instruction, scene: Scene) -> MissionResult: ...


class StaticSceneObserver:
    """Observateur qui renvoie une scène figée. Réservé aux tests et à la démo sans bras."""

    def __init__(self, scene: Scene, repeat: list[Scene] | None = None):
        self._first = scene
        self._next = list(repeat or [])
        self.calls = 0

    def observe(self) -> Scene:
        """Renvoie la scène figée, puis les scènes de suivi si on en a fourni."""
        self.calls += 1
        if self._next:
            return self._next.pop(0)
        return self._first


class AlwaysSuccessVerifier:
    """Vérificateur qui déclare la mission réussie. Utilisé tant que #10 n'existe pas."""

    def __init__(self, explanation: str = "Mission vérifiée : l'objet est à la destination demandée."):
        self._explanation = explanation
        self.calls = 0

    def verify(self, instruction: Instruction, scene: Scene) -> MissionResult:
        self.calls += 1
        return MissionResult(
            status="success",
            attempts=1,
            explanation=self._explanation,
        )

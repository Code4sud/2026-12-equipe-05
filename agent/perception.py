"""Vision branchée sur l'agent, et protocole du vérificateur.

- ``CameraSceneObserver`` lit les caméras de la sandbox et renvoie une ``Scene`` ;
- ``ResultVerifier`` compare la scène finale à la consigne et rend un
  ``MissionResult``. L'implémentation est ``verification.SceneVerifier``.

L'agent reçoit ces objets par argument. ``StaticSceneObserver`` et
``AlwaysSuccessVerifier`` servent aux tests et à la simulation.
"""

from __future__ import annotations

from typing import Protocol

from agent.models import Instruction, MissionResult, Plan, Scene
from vision.calibration import Calibration, load_calibration
from vision.vision import decode_depth, decode_rgb, observe


class SceneObserver(Protocol):
    """Ce que la vision fournit : une scène lue sur les caméras."""

    def observe(self) -> Scene: ...


class ResultVerifier(Protocol):
    """Ce que le vérificateur fournit : un verdict confronté à la consigne.

    ``scene`` est la seconde observation. ``before`` et ``plan`` sont la scène
    et le plan de la tentative : ils disent quel objet devait aller où.
    """

    def verify(
        self,
        instruction: Instruction,
        scene: Scene,
        *,
        before: Scene | None = None,
        plan: Plan | None = None,
    ) -> MissionResult: ...


class CameraSceneObserver:
    """Lit les caméras de la sandbox et renvoie la scène calibrée en mètres."""

    def __init__(self, api: object, calibration: Calibration | None = None):
        self._api = api
        self._calibration = load_calibration() if calibration is None else calibration

    def observe(self) -> Scene:
        scene, _objects, _trays = observe(
            decode_rgb(self._api.get_image("top_rgb")),
            decode_depth(self._api.get_image("top_depth")),
            self._calibration,
        )
        return scene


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
    """Vérificateur qui déclare la mission réussie. Réservé aux tests."""

    def __init__(self, explanation: str = "Mission vérifiée : l'objet est à la destination demandée."):
        self._explanation = explanation
        self.calls = 0

    def verify(self, instruction: Instruction, scene: Scene, **_context) -> MissionResult:
        self.calls += 1
        return MissionResult(
            status="success",
            attempts=1,
            explanation=self._explanation,
        )

"""Garde-fous du contrôleur (issue #6).

Trois rôles : refuser une cible hors du volume de travail, refuser des angles
hors limites de l'URDF, et couper le mouvement en urgence.

Ces contrôles sont locaux, avant tout appel HTTP : une cible refusée ici
n'atteint jamais MoveIt.
"""

from __future__ import annotations

from typing import Dict, Sequence, Tuple

from config.settings import JOINT_LIMITS, WORKSPACE


class SafetyError(RuntimeError):
    """Cible ou commande refusée par un garde-fou, avant l'envoi à la sandbox."""


def check_workspace(x: float, y: float, z: float) -> Tuple[float, float, float]:
    """Vérifie que la cible cartésienne (mètres, base_link) reste dans le volume.

    Lève SafetyError avec la coordonnée fautive et ses bornes sinon.
    """
    for name, value in (("x", x), ("y", y), ("z", z)):
        low, high = WORKSPACE[name]
        if not low <= value <= high:
            raise SafetyError(
                f"cible hors volume de travail : {name}={value:.3f} m "
                f"autorisé [{low:.3f}, {high:.3f}]"
            )
    return (x, y, z)


def check_limits(joints: Dict[str, float]) -> Dict[str, float]:
    """Vérifie des angles articulaires (degrés) contre les limites URDF.

    Lève SafetyError sur un angle hors bornes ou une articulation inconnue.
    """
    unknown = set(joints) - set(JOINT_LIMITS)
    if unknown:
        raise SafetyError(f"articulation(s) inconnue(s) : {sorted(unknown)}")
    for name, value in joints.items():
        low, high = JOINT_LIMITS[name]
        if not low <= value <= high:
            raise SafetyError(
                f"angle hors limites : {name}={value:.1f}° autorisé "
                f"[{low:.1f}, {high:.1f}]"
            )
    return joints


def emergency_stop(api) -> None:
    """Coupe le mouvement en cours (POST /move/stop).

    Ne remonte pas une erreur de transport : en urgence, on a déjà fait ce
    qu'on pouvait et l'appelant doit rester maître de son flux.
    """
    try:
        api.stop()
    except Exception:  # noqa: BLE001 - l'arrêt d'urgence ne doit jamais lever
        pass


def clamp_pose(pose: Sequence[float], name: str = "pose") -> Tuple[float, float, float]:
    """Convertit une séquence de 3 floats en tuple et la vérifie."""
    try:
        x, y, z = (float(v) for v in pose)
    except (TypeError, ValueError) as exc:
        raise SafetyError(f"{name} doit contenir 3 nombres : {pose!r}") from exc
    return check_workspace(x, y, z)

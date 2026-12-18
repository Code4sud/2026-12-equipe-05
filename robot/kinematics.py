"""Cinématique locale du SO-101, en mètres et degrés dans base_link.

URDF TheRobotStudio/SO-ARM100, Simulation/SO101/so101_new_calib.urdf.
Les rotations à quelques microradians d'un quart de tour sont arrondies
pour ramener les trois flexions à un mécanisme plan.
"""

from __future__ import annotations

import cmath
import math
from collections.abc import Mapping, Sequence

import numpy as np

from config.settings import (
    GRASP_MAX_TILT_DEG,
    GRASP_STEP_M,
    JOINT_LIMITS,
    JOINT_NAMES,
    OPEN_JAW_OFFSET_LARGE_M,
    OPEN_JAW_OFFSET_M,
)
from robot.safety import SafetyError, check_limits, check_workspace

_PAN_X = 0.0388353
_SHOULDER = complex(0.0303992, 0.0624 + 0.0542)
_UPPER_ARM = complex(0.028, 0.11257)
_FOREARM = complex(0.1349, 0.0052)
_ROLL_ZERO = 0.0486795
_GRIPPER_LENGTH = 0.0611 + 0.0981274
_JAW_X = 0.0079
_JAW_Y = -0.000218121
_LATERAL = -0.0182778 + 0.0181

# Pose du repère renvoyé par le service, relativement à gripper_frame_link.
# Mesurée à partir de la pose nulle et vérifiée sur des configurations distinctes.
_SERVICE_OFFSET = np.array([-0.00725456, 0.00809579, 0])
_SERVICE_ROLL = math.radians(87.2564)


class KinematicsError(SafetyError):
    """Cible sans solution avec les limites et l'inclinaison demandées."""


def _rotation(angle: float) -> complex:
    return cmath.rect(1, angle)


def _tip_vector(roll: float, jaw_offset: float | None) -> tuple[complex, float]:
    u = _ROLL_ZERO - roll
    x_axis, y_axis = _JAW_X, _JAW_Y
    if jaw_offset is not None:
        # Le doigt fixe de la sandbox est au repère du service. L'ouverture
        # déplace le centre le long de son axe X, presque Y dans l'URDF.
        x_axis += float(_SERVICE_OFFSET[0]) + jaw_offset * math.cos(_SERVICE_ROLL)
        y_axis += float(_SERVICE_OFFSET[1]) + jaw_offset * math.sin(_SERVICE_ROLL)
    return (
        complex(_GRIPPER_LENGTH, -x_axis * math.cos(u) + y_axis * math.sin(u)),
        _LATERAL + x_axis * math.sin(u) + y_axis * math.cos(u),
    )


def forward(
    joints: Mapping[str, float], *, frame: str = "jaws",
    jaw_offset: float = OPEN_JAW_OFFSET_M,
) -> tuple[np.ndarray, np.ndarray]:
    """Renvoie la position et la rotation du repère demandé.

    « jaws » cible le milieu des mâchoires ouvertes. « urdf » désigne
    gripper_frame_link et « sandbox » le repère du service HTTP.
    """
    check_limits(dict(joints))
    pan, lift, elbow, wrist, roll = (math.radians(joints[name]) for name in JOINT_NAMES)
    pitch = lift + elbow + wrist
    if frame not in ("jaws", "urdf", "sandbox"):
        raise ValueError(f"repère inconnu : {frame}")
    tip, lateral = _tip_vector(roll, jaw_offset if frame == "jaws" else None)
    radial = (_SHOULDER + _UPPER_ARM * _rotation(-lift)
              + _FOREARM * _rotation(-lift - elbow) + tip * _rotation(-pitch))
    horizontal = complex(radial.real, lateral) * _rotation(-pan)
    position = np.array([_PAN_X + horizontal.real, horizontal.imag, radial.imag])

    cp, sp = math.cos(pitch), math.sin(pitch)
    ca, sa = math.cos(pan), math.sin(pan)
    approach = np.array([cp * ca, -cp * sa, -sp])
    transverse = np.array([sa, ca, 0])
    down = np.cross(transverse, approach)
    u = _ROLL_ZERO - roll
    jaw_axis = math.sin(u) * transverse + math.cos(u) * down
    orientation = np.column_stack((jaw_axis, np.cross(approach, jaw_axis), approach))
    if frame == "sandbox":
        position += orientation @ _SERVICE_OFFSET
    if frame != "urdf":
        c, s = math.cos(_SERVICE_ROLL), math.sin(_SERVICE_ROLL)
        orientation = orientation @ np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
    return position, orientation


def _pan_roll(
    horizontal: complex, pitch: float, yaw: float | None, side: int,
    alignment: int, jaw_offset: float,
) -> tuple[float, float, complex, float] | None:
    """L'azimut et le roulis se couplent via le décalage latéral des mâchoires."""
    roll = 0.0
    for _ in range(20):
        tip, lateral = _tip_vector(roll, jaw_offset)
        radial_squared = abs(horizontal) ** 2 - lateral ** 2
        if radial_squared < 0:
            return None
        radial = side * math.sqrt(radial_squared)
        pan = cmath.phase(complex(radial, lateral) / horizontal) if horizontal else 0.0
        if yaw is None:
            return pan, roll, tip, radial
        relative_yaw = yaw + pan + alignment * math.pi / 2
        u = math.atan2(-math.sin(pitch) * math.sin(relative_yaw), math.cos(relative_yaw))
        next_roll = math.remainder(_ROLL_ZERO + _SERVICE_ROLL - u, math.tau)
        if abs(math.remainder(next_roll - roll, math.tau)) < 1e-8:
            return pan, roll, tip, radial
        roll = next_roll
    return None


def _solutions(
    x: float, y: float, z: float, pitch: float, yaw: float | None, jaw_offset: float,
):
    horizontal = complex(x - _PAN_X, y)
    for side in (1, -1):
        for alignment in (range(4) if yaw is not None else (0,)):
            orient = _pan_roll(horizontal, pitch, yaw, side, alignment, jaw_offset)
            if orient is None:
                continue
            pan, roll, tip, radial = orient
            wrist_target = complex(radial, z) - _SHOULDER - tip * _rotation(-pitch)
            a, b = abs(_UPPER_ARM), abs(_FOREARM)
            cosine = (abs(wrist_target) ** 2 - a ** 2 - b ** 2) / (2 * a * b)
            if not -1 <= cosine <= 1:
                continue
            for branch in (1, -1):
                relative = branch * math.acos(cosine)
                elbow = cmath.phase(_FOREARM) - cmath.phase(_UPPER_ARM) - relative
                lift = cmath.phase(_UPPER_ARM + _FOREARM * _rotation(-elbow)) - cmath.phase(wrist_target)
                lift = math.remainder(lift, math.tau)
                wrist = pitch - lift - elbow
                angles = tuple(map(math.degrees, (pan, lift, elbow, wrist, roll)))
                if all(low <= angle <= high for angle, (low, high) in zip(angles, JOINT_LIMITS.values())):
                    yield (side, alignment, branch), dict(zip(JOINT_NAMES, angles))


def _solve_path(
    points: Sequence[tuple[float, float, float]], *, yaw_deg: float | None,
    max_tilt_deg: float, jaw_offset: float, vary_tilt: bool = False,
    avoid_roll: float | None = None,
) -> list[dict[str, float]]:
    if (not 0 <= max_tilt_deg < 90 or not math.isfinite(jaw_offset)
            or (yaw_deg is not None and not math.isfinite(yaw_deg))
            or any(not all(map(math.isfinite, point)) for point in points)):
        raise KinematicsError("cible, orientation ou décalage de mâchoire invalide")
    yaw = None if yaw_deg is None else math.radians(yaw_deg)
    # Tester les deux inclinaisons autour de la verticale par pas de 0,25°.
    # Une même inclinaison et une même branche évitent un saut de posture.
    count = max(1, math.ceil(max_tilt_deg / 0.25))
    for index in range(count + 1):
        tilt = max_tilt_deg * index / count
        for direction in ((1, -1) if tilt else (1,)):
            pitch = math.radians(90 + direction * tilt)
            paths: dict[tuple[int, int, int], list[dict[str, float]]] = {}
            for point_index, (x, y, z) in enumerate(points):
                solutions = dict(_solutions(x, y, z, pitch, yaw, jaw_offset))
                if point_index == 0:
                    paths = {key: [joints] for key, joints in solutions.items()}
                else:
                    paths = {key: path + [solutions[key]]
                             for key, path in paths.items() if key in solutions}
                if not paths:
                    break
            paths = _turned(paths, avoid_roll)
            if paths:
                return min(paths.values(), key=lambda path: abs(path[0]["wrist_roll"]))
    if vary_tilt:
        path = _varying_tilt_path(points, yaw, max_tilt_deg, count, jaw_offset, avoid_roll)
        if path is not None:
            return path
    x, y, z = points[-1]
    raise KinematicsError(
        f"cible ou trajet inatteignable vers ({x:.3f}, {y:.3f}, {z:.3f}) m "
        f"avec une pince à {max_tilt_deg:g}° maximum de la verticale"
    )


def _turned(paths, avoid_roll):
    """Trajets dont le poignet est tourné d'au moins 45° par rapport à ``avoid_roll``."""
    if avoid_roll is None:
        return paths
    return {key: path for key, path in paths.items()
            if abs(path[0]["wrist_roll"] - avoid_roll) >= 45}


# Écart horizontal maximal de la pointe à mi-chemin entre deux points d'une
# descente à inclinaison variable (interpolation articulaire de MoveIt).
_MAX_DRIFT_M = 0.004


def _varying_tilt_path(points, yaw, max_tilt_deg, count, jaw_offset, avoid_roll=None):
    """Descente dont l'inclinaison change d'un point à l'autre, même posture partout.

    Près de la base, la pince doit être verticale en bas et inclinée en haut :
    aucune inclinaison unique ne convient (constaté le 17 décembre sur S2 seed 1,
    grand cube à 19 cm). Pour chaque point, on garde l'inclinaison la plus
    verticale de la même branche, et la pointe doit rester à l'aplomb entre deux points.
    """
    tilts = [max_tilt_deg * index / count for index in range(count + 1)]
    best: dict[tuple[int, int, int], list[dict[str, float]]] | None = None
    for x, y, z in points:
        found: dict[tuple[int, int, int], dict[str, float]] = {}
        for tilt in tilts:
            for direction in ((1, -1) if tilt else (1,)):
                for key, joints in _solutions(x, y, z, math.radians(90 + direction * tilt), yaw, jaw_offset):
                    found.setdefault(key, joints)
        if best is None:
            best = {key: [joints] for key, joints in found.items()}
        else:
            best = {
                key: path + [found[key]] for key, path in best.items()
                if key in found and _drift(path[-1], found[key], x, y, jaw_offset) <= _MAX_DRIFT_M
            }
        if not best:
            return None
    best = _turned(best or {}, avoid_roll)
    return min(best.values(), key=lambda path: abs(path[0]["wrist_roll"])) if best else None


def _drift(a: Mapping[str, float], b: Mapping[str, float], x: float, y: float, jaw_offset: float) -> float:
    """Écart horizontal à la verticale visée, pointe au milieu de deux postures."""
    middle = {name: (a[name] + b[name]) / 2 for name in JOINT_NAMES}
    tip, _ = forward(middle, jaw_offset=jaw_offset)
    return math.hypot(tip[0] - x, tip[1] - y)


def inverse(
    x: float, y: float, z: float, *, yaw_deg: float | None = None,
    max_tilt_deg: float = GRASP_MAX_TILT_DEG, jaw_offset: float = OPEN_JAW_OFFSET_M,
) -> dict[str, float]:
    """Cherche la pince la plus verticale, alignée sur une face du cube si connue."""
    return _solve_path([(x, y, z)], yaw_deg=yaw_deg, max_tilt_deg=max_tilt_deg,
                       jaw_offset=jaw_offset)[0]


def jaw_offset_for(size: str | None) -> float:
    """Centre de prise selon l'ouverture utilisée pour cette taille de cube."""
    return OPEN_JAW_OFFSET_LARGE_M if size == "large" else OPEN_JAW_OFFSET_M


def vertical_path(
    x: float, y: float, approach_z: float, target_z: float, *, yaw_deg: float | None = None,
    jaw_offset: float | None = None, avoid_roll: float | None = None,
) -> list[dict[str, float]]:
    """Prévalide et calcule les cibles du haut vers le bas, approche comprise.

    ``avoid_roll`` demande une autre orientation de pince que cet angle de poignet.
    """
    check_workspace(x, y, approach_z)
    check_workspace(x, y, target_z)
    if approach_z <= target_z:
        raise KinematicsError("l'approche doit être plus haute que la cible")
    count = max(1, math.ceil((approach_z - target_z) / GRASP_STEP_M))
    points = [(x, y, approach_z + (target_z - approach_z) * i / count)
              for i in range(count + 1)]
    offset = OPEN_JAW_OFFSET_M if jaw_offset is None else jaw_offset
    try:
        return _solve_path(points, yaw_deg=yaw_deg, max_tilt_deg=GRASP_MAX_TILT_DEG,
                           jaw_offset=offset, avoid_roll=avoid_roll)
    except KinematicsError:
        pass
    # Repli près de la base : inclinaison variable, points tous les 1 cm.
    count = max(2, math.ceil((approach_z - target_z) / 0.01))
    points = [(x, y, approach_z + (target_z - approach_z) * i / count) for i in range(count + 1)]
    return _solve_path(points, yaw_deg=yaw_deg, max_tilt_deg=GRASP_MAX_TILT_DEG,
                       jaw_offset=offset, vary_tilt=True, avoid_roll=avoid_roll)

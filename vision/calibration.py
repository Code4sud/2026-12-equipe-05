"""Calibration caméra du dessus : pixel (u, v) + profondeur → ``base_link``.

Chaîne :

    pixel (u, v) → profondeur → point 3D caméra → base_link (x, y, z)

Modèle sténopé (pinhole) sans distorsion, ce que rend la caméra Gazebo.
Repère caméra (convention OpenCV) : X vers la droite de l'image, Y vers le
bas, Z le long de l'axe optique. La profondeur PNG est la distance le long
de Z (et non la longueur du rayon) : la table plane donne la même valeur
sur toute l'image.

Toutes les fonctions de conversion sont pures : elles ne lisent ni réseau
ni fichier. Les paramètres mesurés sont dans ``config/calibration.json``.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import numpy as np

# Étendue minimale des points de calibration dans leur direction la plus étroite
# (plus petite valeur singulière des positions centrées, en mètres). En dessous,
# les points sont confondus ou alignés et le yaw n'est plus déterminé.
MIN_SPREAD_M = 0.02

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "config" / "calibration.json"

# Caméra regardant vers le bas : X caméra → -y robot, Y caméra → -x robot,
# Z caméra → -z robot. Rotation propre (déterminant +1).
_LOOKING_DOWN = np.array(
    [
        [0.0, -1.0, 0.0],
        [-1.0, 0.0, 0.0],
        [0.0, 0.0, -1.0],
    ]
)


@dataclass(frozen=True)
class Intrinsics:
    """Focales et centre optique, en pixels."""

    fx: float
    fy: float
    cx: float
    cy: float
    width: int
    height: int


@dataclass(frozen=True)
class Calibration:
    """Intrinsèques + pose de la caméra dans ``base_link``.

    ``rotation`` envoie un vecteur du repère caméra dans ``base_link``,
    ``translation`` est la position du centre optique dans ``base_link``.
    """

    intrinsics: Intrinsics
    rotation: np.ndarray
    translation: np.ndarray


# --- conversions (fonctions pures) -----------------------------------------


def pixel_to_camera(u: float, v: float, depth_m: float, intrinsics: Intrinsics) -> np.ndarray:
    """Point 3D dans le repère caméra, en mètres, à partir d'un pixel et de sa profondeur."""
    if depth_m <= 0:
        raise ValueError(f"profondeur invalide : {depth_m} m")
    k = intrinsics
    return np.array(
        [
            (u - k.cx) * depth_m / k.fx,
            (v - k.cy) * depth_m / k.fy,
            depth_m,
        ]
    )


def camera_to_robot(point_camera: Sequence[float], calibration: Calibration) -> np.ndarray:
    """Point du repère caméra vers ``base_link``."""
    return calibration.rotation @ np.asarray(point_camera, dtype=float) + calibration.translation


def pixel_to_robot(
    u: float, v: float, depth_m: float, calibration: Calibration
) -> tuple[float, float, float]:
    """Raccourci : pixel + profondeur mesurée → (x, y, z) en mètres dans ``base_link``."""
    p = camera_to_robot(pixel_to_camera(u, v, depth_m, calibration.intrinsics), calibration)
    return float(p[0]), float(p[1]), float(p[2])


def pixel_to_robot_at_height(
    u: float, v: float, z: float, calibration: Calibration
) -> tuple[float, float, float]:
    """Intersecte le rayon du pixel avec le plan horizontal ``z`` de ``base_link``.

    Utile quand la profondeur manque ou est bruitée mais que la hauteur est
    connue (dessus d'un cube posé sur la table, plateau).
    """
    k = calibration.intrinsics
    ray = calibration.rotation @ np.array([(u - k.cx) / k.fx, (v - k.cy) / k.fy, 1.0])
    if abs(ray[2]) < 1e-9:
        raise ValueError("rayon parallèle au plan demandé")
    s = (z - calibration.translation[2]) / ray[2]
    if s <= 0:
        raise ValueError(f"le plan z={z} m est derrière la caméra")
    p = calibration.translation + s * ray
    return float(p[0]), float(p[1]), float(p[2])


def robot_to_pixel(
    x: float, y: float, z: float, calibration: Calibration
) -> tuple[float, float, float]:
    """Projection inverse : point ``base_link`` → (u, v, profondeur en mètres).

    Sert à dessiner une cible sur l'image et à vérifier la calibration.
    """
    p = calibration.rotation.T @ (np.array([x, y, z], dtype=float) - calibration.translation)
    if p[2] <= 0:
        raise ValueError("point derrière la caméra")
    k = calibration.intrinsics
    return float(k.fx * p[0] / p[2] + k.cx), float(k.fy * p[1] / p[2] + k.cy), float(p[2])


# --- ajustement sur des points de calibration -------------------------------


def looking_down_rotation(yaw_deg: float) -> np.ndarray:
    """Rotation d'une caméra pointée vers le bas, tournée de ``yaw_deg`` autour de z."""
    a = math.radians(yaw_deg)
    rz = np.array(
        [
            [math.cos(a), -math.sin(a), 0.0],
            [math.sin(a), math.cos(a), 0.0],
            [0.0, 0.0, 1.0],
        ]
    )
    return rz @ _LOOKING_DOWN


@dataclass(frozen=True)
class CalibrationPoint:
    """Pixel du bout des mâchoires vu de dessus, et pose renvoyée par ``/state/robot``."""

    u: float
    v: float
    x: float
    y: float
    z: float


@dataclass(frozen=True)
class FitResult:
    calibration: Calibration
    yaw_deg: float
    tip_offset_m: float
    errors_m: tuple[float, ...]

    @property
    def max_error_m(self) -> float:
        return max(self.errors_m)


def _fit_xy(
    points: Sequence[CalibrationPoint],
    intrinsics: Intrinsics,
    camera_z: float,
    yaw_deg: float,
    tip_offset_m: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Translation XY optimale pour un yaw et un décalage de pointe donnés."""
    rotation = looking_down_rotation(yaw_deg)
    seen = []
    for p in points:
        depth = camera_z - p.z
        seen.append((rotation @ pixel_to_camera(p.u, p.v, depth, intrinsics))[:2])
    seen_xy = np.array(seen)
    target = np.array([[p.x, p.y] for p in points])
    t = np.zeros(2)
    # Le bout des mâchoires est en avant du point piloté, dans la direction
    # du bras (radiale depuis la base) : point vu = cible + décalage.
    for _ in range(20):
        tips = seen_xy + t
        radial = tips / np.linalg.norm(tips, axis=1, keepdims=True)
        t = (target + tip_offset_m * radial - seen_xy).mean(axis=0)
    tips = seen_xy + t
    radial = tips / np.linalg.norm(tips, axis=1, keepdims=True)
    errors = np.linalg.norm(tips - tip_offset_m * radial - target, axis=1)
    return t, errors


def fit_calibration(
    points: Sequence[CalibrationPoint],
    intrinsics: Intrinsics,
    camera_z: float,
    yaw_range_deg: tuple[float, float] = (-10.0, 10.0),
    tip_offset_range_m: tuple[float, float] = (0.0, 0.15),
) -> FitResult:
    """Ajuste le yaw de la caméra, sa position XY et le décalage pointe / point piloté.

    Hypothèses, vérifiées sur la sandbox : caméra à la verticale (profondeur
    de la table constante), hauteur ``camera_z`` connue par la profondeur de
    la table, focale mesurée sur les cubes. Recherche exhaustive sur une
    grille fine : 3 paramètres, quelques points, aucune dépendance à scipy.
    """
    if len(points) < 3:
        raise ValueError("au moins trois points de calibration sont nécessaires")
    xy = np.array([[p.x, p.y] for p in points])
    if np.linalg.svd(xy - xy.mean(axis=0), compute_uv=False)[-1] < MIN_SPREAD_M:
        raise ValueError("points de calibration confondus ou alignés : varier x et y")
    best: tuple[float, float, float, np.ndarray, np.ndarray] | None = None
    for yaw in np.arange(yaw_range_deg[0], yaw_range_deg[1] + 1e-9, 0.1):
        for offset in np.arange(tip_offset_range_m[0], tip_offset_range_m[1] + 1e-9, 0.0025):
            t, errors = _fit_xy(points, intrinsics, camera_z, float(yaw), float(offset))
            score = float(errors.max())
            if best is None or score < best[0]:
                best = (score, float(yaw), float(offset), t, errors)
    assert best is not None
    _, yaw, offset, t, errors = best
    calibration = Calibration(
        intrinsics=intrinsics,
        rotation=looking_down_rotation(yaw),
        translation=np.array([t[0], t[1], camera_z]),
    )
    return FitResult(calibration, round(yaw, 2), round(offset, 4), tuple(float(e) for e in errors))


def held_out_errors(
    points: Sequence[CalibrationPoint], intrinsics: Intrinsics, camera_z: float,
    tip_offset_range_m: tuple[float, float] = (0.0, 0.15),
) -> list[float | None]:
    """Erreur (m) de chaque point prédit par un ajustement fait sans lui.

    Plus honnête que ``FitResult.errors_m``, mesurée sur les points du réglage.
    ``None`` si les points restants ne suffisent pas à ajuster.
    """
    errors: list[float | None] = []
    for i, point in enumerate(points):
        try:
            fit = fit_calibration([*points[:i], *points[i + 1 :]], intrinsics, camera_z,
                                  tip_offset_range_m=tip_offset_range_m)
        except ValueError:
            errors.append(None)
            continue
        tip = np.array(pixel_to_robot(point.u, point.v, camera_z - point.z, fit.calibration)[:2])
        driven = tip - fit.tip_offset_m * tip / np.linalg.norm(tip)
        errors.append(float(np.linalg.norm(driven - [point.x, point.y])))
    return errors


# --- lecture / écriture ------------------------------------------------------


def calibration_from_dict(data: dict) -> Calibration:
    k = data["intrinsics"]
    intrinsics = Intrinsics(
        fx=float(k["fx"]),
        fy=float(k["fy"]),
        cx=float(k["cx"]),
        cy=float(k["cy"]),
        width=int(k["width"]),
        height=int(k["height"]),
    )
    extrinsics = data["extrinsics"]
    return Calibration(
        intrinsics=intrinsics,
        rotation=looking_down_rotation(float(extrinsics["yaw_deg"])),
        translation=np.array(extrinsics["camera_position_m"], dtype=float),
    )


def load_calibration(path: str | Path | None = None) -> Calibration:
    """Charge ``config/calibration.json`` (ou le chemin donné)."""
    with open(path or DEFAULT_PATH, encoding="utf-8") as fh:
        data = json.load(fh)
    if path is None and "pose_extrinsics" in data:
        from config import settings

        # Le recul cartésien historique et ses extrinsèques ont été ajustés ensemble.
        if settings.GRASP_MODE == "pose":
            data["extrinsics"] = data["pose_extrinsics"]
    return calibration_from_dict(data)

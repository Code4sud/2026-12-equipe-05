"""Mesures de centrage du banc. Les images OpenCV sont en BGR."""

import math

import cv2
import numpy as np

from config.settings import JOINT_NAMES
from robot.kinematics import forward
from vision.calibration import pixel_to_robot, robot_to_pixel
from vision.vision import object_mask

# Centre de la croix noire du boîtier de caméra dans le repère du service.
# Mesuré à la pose inclinée p6, indépendamment des cubes (voir README).
_CROIX_M = np.array([-.0121, .0669, -.1038])


def decalage_camera_pince(image, couleur):
    """Composante de la couleur cible la plus proche du centre (en pixels)."""
    masque = object_mask(cv2.cvtColor(image, cv2.COLOR_BGR2HSV), couleur)
    _, _, stats, centres = cv2.connectedComponentsWithStats(masque)
    centre = np.array(image.shape[1::-1]) / 2
    candidats = [c - centre for c, s in zip(centres[1:], stats[1:]) if s[4] >= 100]
    if candidats:
        return min(candidats, key=np.linalg.norm).round(2).tolist()
    return None


def centre_pince(image, profondeur, joints, calibration):
    """Retrouve les doigts occultés depuis un repère visible, sans utiliser la cible."""
    p, rotation = forward({k: joints[k] for k in JOINT_NAMES}, frame="sandbox")
    attendu = p + rotation @ _CROIX_M
    masque = (image.max(axis=2) < 85).astype(np.uint8)
    _, labels, stats, centres = cv2.connectedComponentsWithStats(masque)
    for i in np.argsort(stats[:, 4])[::-1]:
        x, y, w, h, aire = stats[i]
        if not (180 <= aire <= 850 and 12 <= min(w, h) <= max(w, h) <= 48):
            continue
        d = float(np.median(profondeur[labels == i])) / 1000
        if d <= 0:
            continue
        croix = np.array(pixel_to_robot(*centres[i], d, calibration))
        if np.linalg.norm(croix - attendu) < .045:
            # Demi-écartement relevé à chaque ouverture, en mètres.
            demi = np.interp(joints["gripper"], [0, 20, 30, 60], [0, .015, .022, .041])
            return croix - rotation @ _CROIX_M - demi * rotation[:, 0]
    return None


def annoter(image, profondeur, joints, cube, cible, calibration):
    """Carré du cube initial, croix de visée et centre mesuré ramené au plan du cube."""
    pixel = cube.pixel
    z = cube.position.z if cube.position else None
    if pixel is None or z is None:
        return None
    # Mesurer sur les pixels d'origine, avant d'ajouter la légende.
    pince = (centre_pince(image, profondeur, joints, calibration)
             if profondeur is not None and joints is not None else None)
    u, v = pixel.u, pixel.v
    rayon = 17 if cube.size == "large" else 12
    cv2.rectangle(image, (u - rayon, v - rayon), (u + rayon, v + rayon), (0, 255, 255), 2)
    point = robot_to_pixel(cible.x, cible.y, cible.z, calibration)
    cv2.drawMarker(image, tuple(map(round, point[:2])), (255, 0, 255), cv2.MARKER_CROSS, 19, 2)
    if pince is None:
        return None
    a, b, _ = robot_to_pixel(*pince[:2], z, calibration)
    cv2.circle(image, (round(a), round(b)), 6, (0, 255, 0), 2)
    delta = (pince[:2] - [cube.position.x, cube.position.y]) * 1000
    return {"ecart_px": round(math.hypot(a - u, b - v), 2),
            "ecart_mm": round(float(np.linalg.norm(delta)), 2),
            "delta_xy_mm": delta.round(2).tolist(), "centre_px": [round(a, 2), round(b, 2)],
            "hauteur_mm": round(float(pince[2] * 1000), 2)}

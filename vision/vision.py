"""Perception par la caméra du dessus : cubes, balles, plateaux.

OpenCV + NumPy, masques HSV. La simulation rend des couleurs franches :

- objets (cubes, balles) saturés : S ≈ 250, teinte rouge 0, jaune 30, bleu 120 ;
- plateaux « light » pâles : S ≈ 60 à 86, teinte rouge 0, jaune 26, bleu 102 ;
- table, bras et décor gris, blancs ou noirs : S < 40.

Une seule image RGB + profondeur suffit. La caméra pince sert seulement
à confirmer qu'un objet est dans la pince (``object_in_gripper``).

Seuils mesurés sur les images de ``tests/fixtures/scenes`` (voir README).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

import cv2
import numpy as np

from agent.models import Pixel, Platform, Position, Scene, SceneObject
from vision.calibration import Calibration, pixel_to_robot, pixel_to_robot_at_height

# --- Seuils réglables --------------------------------------------------------
# Teintes OpenCV (0 à 179). Le rouge fait le tour du cercle : deux plages.

OBJECT_HUES: dict[str, tuple[tuple[int, int], ...]] = {
    "red": ((0, 10), (170, 179)),
    "yellow": ((20, 40),),
    "blue": ((105, 135),),
}
TRAY_HUES: dict[str, tuple[tuple[int, int], ...]] = {
    "red": ((0, 10), (170, 179)),
    "yellow": ((15, 40),),
    "blue": ((90, 115),),
}

OBJECT_MIN_SATURATION = 150
OBJECT_MIN_VALUE = 50
TRAY_SATURATION = (35, 130)
TRAY_MIN_VALUE = 150

# Surfaces minimales en pixels (le plus petit objet fait ~430 px).
OBJECT_MIN_AREA_PX = 150
TRAY_MIN_AREA_PX = 3000

# Plateau entier : 9989 à 10201 px sur S1 à S9. Sous ce seuil, un bord est
# caché (par le bras, en général) et le centre calculé est décalé.
TRAY_FULL_AREA_PX = 9500

# Face supérieure d'un cube : pixels à au moins 80 % de la luminosité max
# du blob (les faces latérales sont nettement plus sombres). À 85 %, l'ombre
# douce d'un montant du cadre sur la face (luminosité 186 → 168 pour un max de
# 216) en retirait une partie : 451 px au lieu de ~560, cube jugé « partiel ».
# À 80 % : aucun partiel sur S1–S9, petits 529–669 px, grands ≥ 1089 px.
TOP_FACE_VALUE_RATIO = 0.80

# Taille : surface de la face supérieure, en pixels.
# Mesuré sur S1 à S9 : petits 529 à 623 px, grands 1089 à 1254 px.
SIZE_AREA_THRESHOLD_PX = 820

# Face supérieure complète : surface typique et minimum accepté par taille.
# En dessous du minimum, le cube est en partie caché et son centre est faux.
FACE_AREA_PX = {"small": 576, "large": 1122}
FACE_MIN_AREA_PX = {"small": 500, "large": 1030}

# Profondeur du dessus d'un cube posé sur la table ou sur un plateau (mm).
# Mesuré : grands 972 à 974, petits 982 à 984.
TOP_DEPTH_MM = {"large": (965, 978), "small": (979, 990)}

# Forme : circularité 4πA/P² du contour complet. Cube vu de dessus ≈ 0,79
# (carré, π/4), balle ≈ 0,87 à 0,90. Loin du centre de l'image, les faces
# latérales arrondissent le contour d'un cube : la surface du blob départage
# (balles 427 à 444 px, cubes aussi ronds plus de 740 px).
BALL_MIN_CIRCULARITY = 0.84
BALL_MAX_AREA_PX = 600

# Profondeur : fenêtre de lecture autour du centre (rayon en pixels).
DEPTH_WINDOW_PX = 2

# Hauteur des objets en mètres, pour placer le dessus quand la profondeur manque.
TABLE_Z_M = -0.02
OBJECT_HEIGHT_M = {"small": 0.025, "large": 0.035, "ball": 0.02}


# --- Résultats ---------------------------------------------------------------


@dataclass
class Detection:
    """Objet détecté (cube ou balle) dans l'image du dessus."""

    type: str  # "cube" ou "ball"
    color: str
    u: int
    v: int
    area_px: int  # surface de la face supérieure (cube) ou du disque (balle)
    size: Optional[str] = None  # "small" / "large", cubes seulement
    depth_m: Optional[float] = None
    on_tray: Optional[str] = None  # id du plateau sous l'objet
    partial: bool = False  # en partie caché : centre et taille peu fiables
    id: str = ""
    # Deux coins voisins de la face supérieure, pour l'orientation (grands cubes).
    face_edge: Optional[tuple[tuple[float, float], tuple[float, float]]] = None


@dataclass
class TrayDetection:
    color: str
    u: int
    v: int
    area_px: int
    contour: np.ndarray = field(repr=False)
    depth_m: Optional[float] = None
    partial: bool = False  # un bord est caché : centre décalé
    id: str = ""

    def contains(self, u: float, v: float) -> bool:
        return cv2.pointPolygonTest(self.contour, (float(u), float(v)), False) >= 0


# --- Entrées -----------------------------------------------------------------


def decode_rgb(png: bytes) -> np.ndarray:
    """PNG de ``/image/top/rgb`` → image BGR (convention OpenCV)."""
    image = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("PNG RGB illisible")
    return image


def decode_depth(png: bytes) -> np.ndarray:
    """PNG 16 bits de ``/image/top/depth`` → tableau uint16 en millimètres."""
    depth = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_UNCHANGED)
    if depth is None or depth.dtype != np.uint16 or depth.ndim != 2:
        raise ValueError("PNG de profondeur illisible ou non 16 bits")
    return depth


def depth_at(depth: np.ndarray, u: int, v: int, radius: int = DEPTH_WINDOW_PX) -> Optional[float]:
    """Profondeur en mètres au pixel (u, v) : médiane des valeurs non nulles autour.

    L'image de profondeur est alignée sur le RGB (même résolution, même pixel).
    """
    h, w = depth.shape
    window = depth[max(0, v - radius) : min(h, v + radius + 1), max(0, u - radius) : min(w, u + radius + 1)]
    values = window[window > 0]
    if values.size == 0:
        return None
    return float(np.median(values)) / 1000.0


# --- Briques -----------------------------------------------------------------


def _hue_mask(hsv: np.ndarray, ranges: tuple[tuple[int, int], ...]) -> np.ndarray:
    hue = hsv[..., 0]
    mask = np.zeros(hue.shape, bool)
    for low, high in ranges:
        mask |= (hue >= low) & (hue <= high)
    return mask


def object_mask(hsv: np.ndarray, color: str) -> np.ndarray:
    """Masque binaire (uint8) des objets saturés de la couleur donnée."""
    mask = (
        _hue_mask(hsv, OBJECT_HUES[color])
        & (hsv[..., 1] >= OBJECT_MIN_SATURATION)
        & (hsv[..., 2] >= OBJECT_MIN_VALUE)
    )
    return mask.astype(np.uint8) * 255


def tray_mask(hsv: np.ndarray, color: str) -> np.ndarray:
    """Masque binaire (uint8) des plateaux pâles de la couleur donnée."""
    low_s, high_s = TRAY_SATURATION
    mask = (
        _hue_mask(hsv, TRAY_HUES[color])
        & (hsv[..., 1] >= low_s)
        & (hsv[..., 1] <= high_s)
        & (hsv[..., 2] >= TRAY_MIN_VALUE)
    )
    return mask.astype(np.uint8) * 255


def detect_color(hsv_pixels: np.ndarray) -> Optional[str]:
    """Couleur dominante d'un ensemble de pixels HSV (N x 3), ou None."""
    pixels = hsv_pixels.reshape(-1, 3)
    pixels = pixels[(pixels[:, 1] >= OBJECT_MIN_SATURATION) & (pixels[:, 2] >= OBJECT_MIN_VALUE)]
    if pixels.size == 0:
        return None
    counts = {
        color: int(_hue_mask(pixels[None, :, :], ranges).sum()) for color, ranges in OBJECT_HUES.items()
    }
    color, count = max(counts.items(), key=lambda item: item[1])
    return color if count > 0 else None


def detect_size(top_face_area_px: float) -> str:
    """« small » ou « large » d'après la surface de la face supérieure du cube."""
    return "large" if top_face_area_px >= SIZE_AREA_THRESHOLD_PX else "small"


def _circularity(contour: np.ndarray) -> float:
    perimeter = cv2.arcLength(contour, True)
    if perimeter == 0:
        return 0.0
    return 4 * math.pi * cv2.contourArea(contour) / perimeter**2


def _centroid(mask: np.ndarray) -> tuple[int, int]:
    m = cv2.moments(mask, binaryImage=True)
    return int(round(m["m10"] / m["m00"])), int(round(m["m01"] / m["m00"]))


def _cluster(mask: np.ndarray, count: int) -> tuple[list[np.ndarray], float]:
    """Partage un masque en ``count`` morceaux (k-means sur les pixels).

    Renvoie aussi l'étalement moyen : distance² moyenne d'un pixel au centre
    de son morceau. Un carré plein de côté c donne c²/6.
    """
    ys, xs = np.nonzero(mask)
    points = np.column_stack([xs, ys]).astype(np.float32)
    cv2.setRNGSeed(0)  # même image, même découpage
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 50, 0.1)
    compactness, labels, _ = cv2.kmeans(points, count, None, criteria, 8, cv2.KMEANS_PP_CENTERS)
    parts = []
    for index in range(count):
        chosen = labels.ravel() == index
        part = np.zeros(mask.shape, np.uint8)
        part[ys[chosen], xs[chosen]] = 1
        parts.append(part)
    return parts, compactness / len(points)


def split_touching_cubes(top: np.ndarray, depth: Optional[np.ndarray] = None) -> list[tuple[np.ndarray, str]]:
    """Sépare des cubes collés de même couleur : (face supérieure, taille) par cube.

    ``top`` est le masque des faces supérieures d'un blob. Liste vide s'il n'y
    a qu'un cube. Avec la profondeur, petits et grands cubes sont d'abord
    séparés par la hauteur de leur dessus. Sans elle, on garde l'hypothèse
    (taille, nombre) la plus proche en surface et en étalement ; un mélange de
    tailles n'est alors pas reconnu.
    """
    cubes: list[tuple[np.ndarray, str]] = []
    if depth is not None:
        kernel = np.ones((5, 5), np.uint8)  # efface les bandes de faces latérales
        for size, (near, far) in TOP_DEPTH_MM.items():
            layer = cv2.morphologyEx(top & ((depth >= near) & (depth <= far)), cv2.MORPH_OPEN, kernel)
            count = round(int(layer.sum()) / FACE_AREA_PX[size])
            if count:
                cubes += [(part, size) for part in _cluster(layer, count)[0]]
    else:
        best = math.inf
        area = int(top.sum())
        for size, unit in FACE_AREA_PX.items():
            count = max(1, round(area / unit))
            parts, spread = _cluster(top, count)
            error = abs(area / (count * unit) - 1) + abs(spread / (unit / 6) - 1)
            if error < best:
                best, cubes = error, [(part, size) for part in parts]
    return cubes if len(cubes) > 1 else []


def _single_cube(color: str, top: np.ndarray, depth: Optional[np.ndarray]) -> Detection:
    area = int(top.sum())
    u, v = _centroid(top)
    size = detect_size(area)
    if depth is not None:
        # Un grand cube à moitié caché a la surface d'un petit : sa hauteur le trahit.
        near, far = TOP_DEPTH_MM["large"]
        if near <= np.median(depth[top > 0]) <= far:
            size = "large"
    return Detection("cube", color, u, v, area, size=size, partial=area < FACE_MIN_AREA_PX[size],
                     face_edge=_face_edge(top, size))


def _face_edge(top: np.ndarray, size: str) -> Optional[tuple[tuple[float, float], tuple[float, float]]]:
    """Un côté de la face supérieure d'un grand cube (deux pixels).

    Un grand cube (35 mm) pris en biais présente jusqu'à 49 mm, plus que les
    44 mm de la pince ouverte : elle doit s'aligner sur une face. Un petit cube
    (25 mm) passe sous tous les angles, son réglage sans rotation est conservé.
    """
    if size != "large":
        return None
    contours, _ = cv2.findContours(top.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    corners = cv2.boxPoints(cv2.minAreaRect(max(contours, key=cv2.contourArea)))
    return tuple(map(float, corners[0])), tuple(map(float, corners[1]))


# --- Détecteurs --------------------------------------------------------------


def detect_cubes(rgb: np.ndarray, depth: Optional[np.ndarray] = None) -> list[Detection]:
    """Cubes et balles de l'image du dessus (BGR).

    Le centre retenu est celui de la face supérieure : pour une caméra à la
    verticale, il est sur l'axe vertical du cube, contrairement au centre du
    blob complet que tirent les faces latérales.

    Des cubes collés de même couleur sont séparés. Un cube en partie caché
    est gardé mais marqué ``partial``.
    """
    hsv = cv2.cvtColor(rgb, cv2.COLOR_BGR2HSV)
    value = hsv[..., 2]
    kernel = np.ones((3, 3), np.uint8)
    found: list[Detection] = []
    for color in OBJECT_HUES:
        mask = cv2.morphologyEx(object_mask(hsv, color), cv2.MORPH_OPEN, kernel)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
        for label in range(1, count):
            if stats[label, cv2.CC_STAT_AREA] < OBJECT_MIN_AREA_PX:
                continue
            blob = (labels == label).astype(np.uint8)
            contours, _ = cv2.findContours(blob, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
            contour = max(contours, key=cv2.contourArea)
            blob_area = int(blob.sum())
            if blob_area <= BALL_MAX_AREA_PX and _circularity(contour) >= BALL_MIN_CIRCULARITY:
                (cu, cv_), _ = cv2.minEnclosingCircle(contour)
                detections = [Detection("ball", color, int(round(cu)), int(round(cv_)), blob_area)]
            else:
                top = blob & (value >= TOP_FACE_VALUE_RATIO * value[blob > 0].max())
                detections = []
                for part, size in split_touching_cubes(top, depth):
                    u, v = _centroid(part)
                    area = int(part.sum())
                    partial = area < FACE_MIN_AREA_PX[size]
                    detections.append(Detection("cube", color, u, v, area, size=size, partial=partial,
                                                face_edge=_face_edge(part, size)))
                detections = detections or [_single_cube(color, top, depth)]
            for detection in detections:
                if depth is not None:
                    detection.depth_m = depth_at(depth, detection.u, detection.v)
                found.append(detection)
    return found


def detect_trays(rgb: np.ndarray, depth: Optional[np.ndarray] = None) -> list[TrayDetection]:
    """Plateaux pâles de l'image du dessus (BGR).

    Un cube posé dessus fait un trou dans le masque : l'enveloppe convexe
    rend la surface complète du plateau.
    """
    hsv = cv2.cvtColor(rgb, cv2.COLOR_BGR2HSV)
    kernel = np.ones((5, 5), np.uint8)
    found: list[TrayDetection] = []
    for color in TRAY_HUES:
        mask = cv2.morphologyEx(tray_mask(hsv, color), cv2.MORPH_CLOSE, kernel)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            hull = cv2.convexHull(contour)
            area = cv2.contourArea(hull)
            if area < TRAY_MIN_AREA_PX:
                continue
            m = cv2.moments(hull)
            u, v = int(round(m["m10"] / m["m00"])), int(round(m["m01"] / m["m00"]))
            tray = TrayDetection(color, u, v, int(area), hull, partial=area < TRAY_FULL_AREA_PX)
            if depth is not None:
                tray.depth_m = depth_at(depth, u, v)
            found.append(tray)
    return found


def assign_ids(objects: list[Detection], trays: list[TrayDetection]) -> None:
    """Identifiants stables pour une observation : type, couleur, rang de gauche à droite.

    Exemple : ``cube_blue_1`` est le cube bleu le plus à gauche de l'image.
    Marque aussi ``on_tray`` quand le centre de l'objet tombe dans un plateau.
    """
    for kind_trays in _group(trays, lambda t: t.color):
        for rank, tray in enumerate(sorted(kind_trays, key=lambda t: (t.u, t.v)), start=1):
            tray.id = f"platform_{tray.color}_{rank}"
    for group in _group(objects, lambda o: (o.type, o.color)):
        for rank, obj in enumerate(sorted(group, key=lambda o: (o.u, o.v)), start=1):
            obj.id = f"{obj.type}_{obj.color}_{rank}"
            obj.on_tray = next((t.id for t in trays if t.contains(obj.u, obj.v)), None)


def _group(items, key):
    groups: dict = {}
    for item in items:
        groups.setdefault(key(item), []).append(item)
    return groups.values()


# --- Scène -------------------------------------------------------------------


def _object_position(obj: Detection, calibration: Calibration) -> Position:
    if obj.depth_m:
        x, y, z = pixel_to_robot(obj.u, obj.v, obj.depth_m, calibration)
    else:
        height = OBJECT_HEIGHT_M["ball" if obj.type == "ball" else obj.size or "small"]
        x, y, z = pixel_to_robot_at_height(obj.u, obj.v, TABLE_Z_M + height, calibration)
    return Position(x=round(x, 4), y=round(y, 4), z=round(z, 4))


def _face_yaw(obj: Detection, calibration: Calibration) -> Optional[float]:
    """Orientation d'une face du cube dans ``base_link``, en degrés modulo 90."""
    if obj.face_edge is None or obj.partial:
        return None
    (x0, y0, _), (x1, y1, _) = (
        pixel_to_robot_at_height(u, v, TABLE_Z_M + OBJECT_HEIGHT_M[obj.size], calibration)
        for u, v in obj.face_edge
    )
    return round(math.remainder(math.degrees(math.atan2(y1 - y0, x1 - x0)), 90), 2)


def _tray_position(tray: TrayDetection, calibration: Calibration) -> Position:
    if tray.depth_m:
        x, y, _ = pixel_to_robot(tray.u, tray.v, tray.depth_m, calibration)
    else:
        x, y, _ = pixel_to_robot_at_height(tray.u, tray.v, TABLE_Z_M, calibration)
    return Position(x=round(x, 4), y=round(y, 4))


def observe(
    rgb: np.ndarray,
    depth: Optional[np.ndarray] = None,
    calibration: Optional[Calibration] = None,
) -> tuple[Scene, list[Detection], list[TrayDetection]]:
    """Image du dessus → ``Scene`` du contrat, plus les détections brutes.

    Sans calibration, ``position`` reste vide (le contrat le permet).
    Avec, ``position`` est en mètres dans ``base_link`` ; ``z`` d'un objet
    est celui de son dessus.
    """
    objects = detect_cubes(rgb, depth)
    trays = detect_trays(rgb, depth)
    assign_ids(objects, trays)
    scene = Scene(
        objects=[
            SceneObject(
                id=o.id,
                type=o.type,
                color=o.color,
                size=o.size,
                pixel=Pixel(u=o.u, v=o.v),
                position=_object_position(o, calibration) if calibration else None,
                on_tray=o.on_tray,
                partial=o.partial,
                yaw_deg=_face_yaw(o, calibration) if calibration else None,
            )
            for o in sorted(objects, key=lambda o: o.id)
        ],
        platforms=[
            Platform(
                id=t.id,
                color=t.color,
                pixel=Pixel(u=t.u, v=t.v),
                position=_tray_position(t, calibration) if calibration else None,
                partial=t.partial,
            )
            for t in sorted(trays, key=lambda t: t.id)
        ],
    )
    return scene, objects, trays


# --- Caméra pince ------------------------------------------------------------

# Zone des mâchoires dans l'image 800 x 600 de la caméra pince (fractions
# largeur / hauteur). Elle suit leur silhouette : la table visible à côté
# d'elles n'en fait pas partie.
GRIPPER_ZONE = ((0.39, 0.69), (0.48, 0.69), (0.57, 0.78), (0.57, 1.00), (0.30, 1.00), (0.30, 0.80))

# Part minimale de la zone couverte par une seule couleur. Un cube tenu est
# tout près de la caméra et la remplit largement. Provisoire : aucune image
# de vraie saisie n'a encore pu être enregistrée.
GRIPPER_MIN_FILL = 0.10


def object_in_gripper(gripper_rgb: np.ndarray) -> tuple[bool, Optional[str]]:
    """Confirme qu'un objet coloré est entre les mâchoires après une saisie.

    Ne sert pas à localiser la scène : seulement à vérifier la prise. À appeler
    après la remontée : pince basse, un cube resté sur la table juste sous
    l'ouverture des mâchoires peut encore être pris pour un cube tenu.
    """
    h, w = gripper_rgb.shape[:2]
    zone = np.zeros((h, w), np.uint8)
    polygon = np.array([(round(x * w), round(y * h)) for x, y in GRIPPER_ZONE], np.int32)
    cv2.fillPoly(zone, [polygon], 1)
    pixels = cv2.cvtColor(gripper_rgb, cv2.COLOR_BGR2HSV)[zone > 0]
    color = detect_color(pixels)
    if color is None:
        return False, None
    fill = np.count_nonzero(object_mask(pixels[None, :, :], color)) / len(pixels)
    return (True, color) if fill >= GRIPPER_MIN_FILL else (False, None)

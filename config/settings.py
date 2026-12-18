"""Configuration du client de la sandbox iQANTO.

Toutes les valeurs viennent de l'environnement quand elles existent,
jamais d'une adresse en dur dans le code métier.
"""

import json
import math
import os
from pathlib import Path

# --- Sandbox ---------------------------------------------------------------

BASE_URL = os.environ.get(
    "SANDBOX_BASE_URL",
    "http://paiper-sandox.tail21cccc.ts.net:3012",
)

# Délai d'attente d'une requête HTTP, en secondes.
HTTP_TIMEOUT = float(os.environ.get("SANDBOX_HTTP_TIMEOUT", "30.0"))

# Délai maximal de wait_until_idle() avant TimeoutError, en secondes.
IDLE_TIMEOUT = float(os.environ.get("SANDBOX_IDLE_TIMEOUT", "60.0"))
# Pendant une mission, attente maximale du retour de la sandbox après une coupure
# (secondes). Constaté le 18 décembre : connexions fermées, retour en 5 à 30 s.
RECONNECT_TIMEOUT = float(os.environ.get("SANDBOX_RECONNECT_TIMEOUT", "45.0"))

# Fréquence de sondage de /state/robot dans wait_until_idle(), en secondes.
POLL_INTERVAL = float(os.environ.get("SANDBOX_POLL_INTERVAL", "0.25"))

# --- Limites du SO-101F (valeurs du schéma OpenAPI / URDF) -----------------

# Cible cartésienne de la pointe (mètres, repère base_link).
POSE_LIMITS = {
    "x": (-0.5, 0.5),
    "y": (-0.5, 0.5),
    "z": (-0.02, 0.5),
}

# Cibles articulaires en degrés.
JOINT_LIMITS = {
    "shoulder_pan": (-109.9, 109.9),
    "shoulder_lift": (-89.9, 74.9),
    "elbow_flex": (-91.5, 74.9),
    "wrist_flex": (-91.5, 64.9),
    "wrist_roll": (-74.9, 119.9),
}

# Position de pince en degrés.
GRIPPER_LIMIT = (0.0, 94.9)
GRIPPER_DEFAULT = 17.0

# Contrôle de la pince après un mouvement (degrés). Mesuré : cible 20 atteinte
# à 20,0. Une fermeture qui s'arrête au moins GRIPPER_MIN_TRAVEL avant la
# cible, après avoir bougé, signale un objet entre les mâchoires.
GRIPPER_TOLERANCE = float(os.environ.get("GRIPPER_TOLERANCE", "2.0"))
GRIPPER_MIN_TRAVEL = float(os.environ.get("GRIPPER_MIN_TRAVEL", "5.0"))
# Ouverture : seule compte une pince assez ouverte pour passer autour du cube.
# Constaté : ouverture vers 60 arrêtée à 58 en fin de course lente, puis jugée
# en échec alors que la pince finissait de s'ouvrir.
GRIPPER_OPEN_TOLERANCE = float(os.environ.get("GRIPPER_OPEN_TOLERANCE", "6.0"))

# Avant chaque ordre, attente que le bras se libère (fin de course de la pince,
# stabilisation après un chargement ou un arrêt) au lieu d'un refus immédiat.
READY_TIMEOUT = float(os.environ.get("SANDBOX_READY_TIMEOUT", "15.0"))

# Attente après un mouvement. Mesuré le 2026-12-17 : le POST d'un mouvement
# rend la main quand MoveIt a fini (final_joints_deg déjà à la cible), puis
# l'état publié converge lentement (≈ 5 s pour le dernier degré) et la pince
# met ≈ 12 s à repasser « au repos ». La sandbox accepte l'ordre suivant
# pendant cette convergence. « tolerance » attend d'être à JOINT_SETTLE_DEG de
# la cible (au plus SETTLE_TIMEOUT s) ; « idle » rétablit l'attente complète.
WAIT_MODE = os.environ.get("SANDBOX_WAIT", "tolerance")
if WAIT_MODE not in ("tolerance", "idle"):
    raise ValueError("SANDBOX_WAIT doit valoir tolerance ou idle")
JOINT_SETTLE_DEG = float(os.environ.get("JOINT_SETTLE_DEG", "1.5"))
SETTLE_TIMEOUT = float(os.environ.get("SETTLE_TIMEOUT", "4.0"))

# Suivi de l'angle : la pince met ~5 s pour 50 degrés et l'API signale le
# mouvement avec retard. Angle figé = variation <= GRIPPER_STEADY_DEG sur
# GRIPPER_STEADY_READS lectures ; sans départ après GRIPPER_START_TIMEOUT s,
# la commande est jugée sans effet.
GRIPPER_STEADY_DEG = float(os.environ.get("GRIPPER_STEADY_DEG", "0.3"))
GRIPPER_STEADY_READS = int(os.environ.get("GRIPPER_STEADY_READS", "4"))
GRIPPER_START_TIMEOUT = float(os.environ.get("GRIPPER_START_TIMEOUT", "3.0"))
# Délai avant de juger qu'une commande de pince n'a rien fait. Constaté le
# 17 décembre sur S1 seed 1, simulation ralentie : la fermeture a démarré après
# plus de 3 s. Le bras a reculé en croyant la prise ratée, cube serré entre les
# doigts, puis la reprise a saisi à vide à l'ancienne place.
GRIPPER_DEPART_TIMEOUT = float(os.environ.get("GRIPPER_DEPART_TIMEOUT", "10.0"))

# Noms des articulations manipulées par move_joints(), dans l'ordre.
JOINT_NAMES = tuple(JOINT_LIMITS)

# Scénarios chargeables par POST /sandbox/scenario/{id}.
SCENARIO_IDS = ("S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9")

# --- Volume de travail utilisé (issue #6) ----------------------------------
# Boîte de sécurité à l'intérieur des limites de l'API (±0,5 m). En mode
# joints, les cibles sont au bout des mâchoires : la boîte doit couvrir toute la
# zone des objets (jusqu'à ~0,42 m). La portée réelle est contrôlée par la
# cinématique inverse et TOP_DOWN_MAX_RADIUS_M.

WORKSPACE = {
    "x": (float(os.environ.get("WS_X_MIN", "0.05")),
          float(os.environ.get("WS_X_MAX", "0.45"))),
    "y": (float(os.environ.get("WS_Y_MIN", "-0.45")),
          float(os.environ.get("WS_Y_MAX", "0.45"))),
    # z = -0.02 correspond à la surface de la table (origine : 2 cm au-dessus).
    "z": (float(os.environ.get("WS_Z_MIN", "-0.02")),
          float(os.environ.get("WS_Z_MAX", "0.35"))),
}

# --- Hauteurs de la séquence pick and place (mètres, repère base_link) -----
# Réglées sur le simulateur, jamais écrites en dur dans le contrôleur.

# Position de sécurité : loin des objets, bras dégagé.
SAFE_POSE = (
    float(os.environ.get("SAFE_X", "0.20")),
    float(os.environ.get("SAFE_Y", "0.00")),
    float(os.environ.get("SAFE_Z", "0.22")),
)

# Rotation de la base (degrés) pour sortir le bras de l'image du dessus. À
# SAFE_POSE il cache le centre de la table ; tourné sur le côté, il passe
# derrière la zone des objets. À confirmer sur une vraie image.
OBSERVE_PAN_DEG = float(os.environ.get("OBSERVE_PAN_DEG", "90.0"))

# Altitude de passage au-dessus d'un objet ou d'un plateau.
APPROACH_Z = float(os.environ.get("APPROACH_Z", "0.08"))

GRASP_MODE = os.environ.get("GRASP_MODE", "joints")
if GRASP_MODE not in ("pose", "joints"):
    raise ValueError("GRASP_MODE doit valoir pose ou joints")

# Dessus de la table (mètres, base_link).
TABLE_Z = float(os.environ.get("TABLE_Z", "-0.020"))

# Altitude de saisie selon la taille du cube (centre de la pince sur le cube).
# Table à −20 mm, dessus du petit cube à +5 mm. En mode articulaire,
# les doigts doivent descendre sous la face supérieure pour serrer le cube.
GRASP_Z_SMALL = float(os.environ.get(
    "GRASP_Z_SMALL", "-0.010" if GRASP_MODE == "joints" else "0.035"
))
# Grand cube : dessus à +15 mm. À -5 mm, les doigts sont 20 mm sous la face
# supérieure et 15 mm au-dessus de la table. À +60 mm, ils se fermaient à vide.
GRASP_Z_LARGE = float(os.environ.get(
    "GRASP_Z_LARGE", "-0.005" if GRASP_MODE == "joints" else "0.060"
))

# Altitude de dépôt : légèrement au-dessus du fond du plateau.
PLACE_Z = float(os.environ.get("PLACE_Z", "0.045"))

# Rayon horizontal du bout des mâchoires, avant compensation de TIP_OFFSET_M.
# Voir README.md pour l'estimation géométrique et la marge retenue.
TOP_DOWN_MAX_RADIUS_M = float(os.environ.get("TOP_DOWN_MAX_RADIUS_M", "0.41"))
if not math.isfinite(TOP_DOWN_MAX_RADIUS_M) or TOP_DOWN_MAX_RADIUS_M <= 0:
    raise ValueError("TOP_DOWN_MAX_RADIUS_M doit être un rayon positif et fini")

# --- Pince (degrés, plage 0 à 94.9) ----------------------------------------
# Valeurs provisoires : à mesurer sur la sandbox (butée ouverte / saisie ferme).

GRIPPER_OPEN = float(os.environ.get("GRIPPER_OPEN", "30.0"))
GRIPPER_GRASP = float(os.environ.get("GRIPPER_GRASP", "0.0"))

# --- Garde-fous du plan -----------------------------------------------------

# Nombre maximal d'étapes acceptées par execute_plan().
MAX_PLAN_STEPS = int(os.environ.get("MAX_PLAN_STEPS", "16"))

# --- Planificateur (issue #9) ------------------------------------------------

# Repère ROS base_link : +x devant le robot, +y à sa gauche. Si la caméra et
# le jury lisent la scène dans l'autre sens, passer LEFT_IS_POSITIVE_Y=0.
LEFT_IS_POSITIVE_Y = os.environ.get("LEFT_IS_POSITIVE_Y", "1") != "0"

# Un objet dont le centre est à moins de cette distance horizontale du
# centre d'un plateau est considéré posé dessus (mètres). Mesuré : 101 px de
# côté à 1,007 m, soit 5,3 cm de demi-côté. Ne sert que si la vision n'a pas
# déjà rempli ``on_tray``.
TRAY_HALF_SIZE = float(os.environ.get("TRAY_HALF_SIZE", "0.053"))

# Hauteur maximale du dessus d'un objet posé (mètres, base_link). Mesuré :
# environ 0,005 (petit cube) et 0,015 (grand). Au-delà, il est encore tenu.
PLACED_TOP_Z_MAX = float(os.environ.get("PLACED_TOP_Z_MAX", "0.025"))

# Dessus d'une balle à partir duquel elle prend la place d'un grand cube (mètres).
# Mesuré : 0,005 pour une petite balle (25 mm), 0,016 pour une grosse (36 mm).
BALL_LARGE_TOP_Z = float(os.environ.get("BALL_LARGE_TOP_Z", "0.010"))

# Écart entre deux cubes déposés sur un même plateau (mètres). Doit rester
# inférieur à TRAY_HALF_SIZE pour que les dépôts décalés restent sur le plateau.
DROP_SPACING = float(os.environ.get("DROP_SPACING", "0.03"))
# Même écart quand un grand cube (3,5 cm) est en jeu : à 3 cm, ils se chevauchent.
DROP_SPACING_LARGE = float(os.environ.get("DROP_SPACING_LARGE", "0.04"))
# Marge en plus de cet écart pour que la pince s'ouvre sans toucher le voisin.
DROP_CLEARANCE = float(os.environ.get("DROP_CLEARANCE", "0.01"))

# Distance entre le point piloté par /move/pose/manipulator et le bout des
# mâchoires, dans la direction du bras (mètres). Mesurée par la calibration,
# donc lue dans config/calibration.json.
_CALIBRATION = json.loads((Path(__file__).parent / "calibration.json").read_text(encoding="utf-8"))
TIP_OFFSET_M = float(os.environ.get("TIP_OFFSET_M", _CALIBRATION["tip_offset_m"]))

# Rangement (#12) : un cube dont la taille apparente change (en partie caché) reste
# le même s'il a bougé de moins de cette distance entre deux photos (mètres). Un cube fait 2,5 à 3,5 cm.
SAME_OBJECT_RADIUS = float(os.environ.get("SAME_OBJECT_RADIUS", "0.03"))

# Nombre maximal de replanifications après un échec, pour une même consigne.
MAX_ATTEMPTS = int(os.environ.get("MAX_ATTEMPTS", "3"))

# --- Oreus (issue #8) -------------------------------------------------------
# Hôte de l'API (https://app.oreus.ai). Le chemin
# /api/v1/external/inference/chat/completions est ajouté par l'adaptateur.
# Clé de modèle, pas clé d'agent : seule la clé de modèle accepte tools.
# Aucun secret dans le code ni dans le dépôt. Sans ces réglages, l'agent
# fonctionne avec son parseur local, sans appel réseau.

OREUS_BASE_URL = os.environ.get("OREUS_BASE_URL", "")
OREUS_API_KEY = os.environ.get("OREUS_API_KEY", "")
OREUS_MODEL = os.environ.get("OREUS_MODEL", "")

# Délai d'attente d'une réponse du service du modèle, en secondes.
OREUS_HTTP_TIMEOUT = float(os.environ.get("OREUS_HTTP_TIMEOUT", "30.0"))

# --- Saisie cartésienne échantillonnée en cibles articulaires -----------------

GRASP_MAX_TILT_DEG = float(os.environ.get("GRASP_MAX_TILT_DEG", "45"))
# Une descente de 4,5 cm en un seul move_joints s'écarte d'au plus ~1,4 mm de
# la verticale (interpolation articulaire, calculée sur 25 à 38 cm de portée) ;
# chaque pas coûte ≈ 5 s de planification côté sandbox.
GRASP_STEP_M = float(os.environ.get("GRASP_STEP_M", "0.06"))
# Décalage signé du centre de prise ouvert le long de +X du repère sandbox.
# À 30°, écart de 56 px à 0,74 m entre les bouts des doigts, soit 44 mm.
OPEN_JAW_OFFSET_M = float(os.environ.get("OPEN_JAW_OFFSET_M", "-0.022"))
# Grand cube : à 30° la pince s'arrête vers 25,5°, soit ~36 mm pour un cube de
# 35 mm. Constaté le 17 décembre sur S2 seed 1 : le cube se coince à la
# descente et la pince ne peut plus se fermer. On ouvre donc plus grand et on
# recentre la cible entre les doigts. Écart estimé par interpolation linéaire
# entre 30° (44 mm) et 60° (82 mm) : 63 mm à 45°, à mesurer dans Gazebo.
GRIPPER_OPEN_LARGE = float(os.environ.get("GRIPPER_OPEN_LARGE", "45.0"))
OPEN_JAW_OFFSET_LARGE_M = float(os.environ.get("OPEN_JAW_OFFSET_LARGE_M", "-0.0315"))
if not 0 <= GRASP_MAX_TILT_DEG < 90:
    raise ValueError("GRASP_MAX_TILT_DEG doit être compris entre 0 et 90° exclu")
if not math.isfinite(GRASP_STEP_M) or GRASP_STEP_M <= 0:
    raise ValueError("GRASP_STEP_M doit être un pas positif et fini")
if not math.isfinite(OPEN_JAW_OFFSET_M):
    raise ValueError("OPEN_JAW_OFFSET_M doit être fini")

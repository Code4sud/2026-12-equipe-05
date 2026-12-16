"""Configuration du client de la sandbox iQANTO.

Toutes les valeurs viennent de l'environnement quand elles existent,
jamais d'une adresse en dur dans le code métier.
"""

import os

# --- Sandbox ---------------------------------------------------------------

BASE_URL = os.environ.get(
    "SANDBOX_BASE_URL",
    "http://paiper-sandox.tail21cccc.ts.net:3012",
)

# Délai d'attente d'une requête HTTP, en secondes.
HTTP_TIMEOUT = float(os.environ.get("SANDBOX_HTTP_TIMEOUT", "30.0"))

# Délai maximal de wait_until_idle() avant TimeoutError, en secondes.
IDLE_TIMEOUT = float(os.environ.get("SANDBOX_IDLE_TIMEOUT", "60.0"))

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

# Noms des articulations manipulées par move_joints(), dans l'ordre.
JOINT_NAMES = tuple(JOINT_LIMITS)

# Scénarios chargeables par POST /sandbox/scenario/{id}.
SCENARIO_IDS = ("S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9")

"""Vérification manuelle de la client de la sandbox (issue #3).

Sandbox allumée, lancer depuis la racine du dépôt :

    python scripts/manual_check.py

Le script : lit l'état, sauvegarde les trois images, ouvre puis ferme
la pince, fait un petit déplacement, charge S1, puis reset la sandbox.
Chaque étape s'arrête proprement si un mouvement MoveIt échoue.
"""

import sys
import time
from pathlib import Path

# Exécutable depuis n'importe quel dossier : la racine du dépôt entre dans sys.path.
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from robot.robot_api import MotionFailedError, SandboxClient, SandboxError

OUT_DIR = ROOT / "captures" / "manual_check"


def step(label: str) -> None:
    print(f"\n=== {label} ===")


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    api = SandboxClient()

    step("État du robot")
    state = api.get_state()
    status, move = state["status"], state["move"]["data"]
    print(f"connecté : {status['connected']} · mode : {status['mode']}")
    print(f"pose : {state['pose']['data']}")
    print(f"mouvement : {move['state']} · succès dernier : {move['success']}")

    step("Images (top rgb, top depth, gripper rgb)")
    for view in ("top_rgb", "top_depth", "gripper_rgb"):
        png = api.get_image(view)
        path = OUT_DIR / f"{view}.png"
        path.write_bytes(png)
        print(f"{view} : {len(png)} octets -> {path}")

    step("Pince : ouverture puis fermeture")
    api.move_gripper(gripper=60.0)  # ouvre franchement (Bornes 0..94.9)
    print("pince ouverte")
    api.move_gripper(gripper=17.0)  # valeur par défaut du schéma
    print("pince revenue à la valeur par défaut")

    step("Petit déplacement cartésien")
    state = api.get_state()
    pose = state["pose"]["data"]
    target_x = min(pose["x"] + 0.03, 0.5)
    api.move_pose(x=target_x, y=pose["y"], z=max(pose["z"], 0.05))
    print(f"pointe déplacée vers x={target_x:.3f} m")

    step("Chargement du scénario S1")
    print("S1 chargé :", api.load_scenario("S1"))

    step("Reset de la sandbox")
    print("reset accepté :", api.reset())
    print("\nTous les points d'entrée répondent. Vérification terminée.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except MotionFailedError as exc:
        print(f"\nÉCHEC du mouvement ({exc.status}) : {exc.error_message}")
        print("Arrêt du script : la commande suivante n'est pas envoyée.")
        sys.exit(1)
    except SandboxError as exc:
        print(f"\nErreur sandbox : {exc}")
        sys.exit(1)

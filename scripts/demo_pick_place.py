"""Démonstration manuelle du contrôleur pick and place (issue #6).

Sans LLM : charge S1, saisit le cube bleu avec des coordonnées écrites à la
main, le dépose sur le plateau, puis rentre en position de sécurité.

Sandbox allumée (VPN Tailscale), depuis la racine du dépôt :

    python scripts/demo_pick_place.py

Les coordonnées par défaut sont des VALEURS PROVISOIRES à relever sur la
sandbox (repère base_link, origine 2 cm au-dessus de la table) :

    python scripts/demo_pick_place.py --cube-x 0.27 --cube-y -0.06 \
        --tray-x 0.28 --tray-y 0.07

En mode joints, mesurer au bout des mâchoires. Avec GRASP_MODE=pose,
renseigner les coordonnées du point piloté par MoveIt.
"""

import argparse
import sys
from pathlib import Path

# Exécutable depuis n'importe quel dossier : la racine du dépôt entre dans sys.path.
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import APPROACH_Z, GRASP_MODE, GRASP_Z_SMALL, PLACE_Z, SAFE_POSE
from robot.kinematics import vertical_path
from robot.robot_api import MotionFailedError, SandboxClient, SandboxError
from robot.robot_controller import execute_place, execute_pick
from robot.safety import SafetyError

# Coordonnées provisoires : à remplacer par les valeurs relevées sur S1.
DEFAULT_CUBE = (0.27, -0.06) if GRASP_MODE == "joints" else (0.22, -0.05)
DEFAULT_TRAY = (0.28, 0.07) if GRASP_MODE == "joints" else (0.22, 0.12)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cube-x", type=float, default=DEFAULT_CUBE[0])
    parser.add_argument("--cube-y", type=float, default=DEFAULT_CUBE[1])
    parser.add_argument("--tray-x", type=float, default=DEFAULT_TRAY[0])
    parser.add_argument("--tray-y", type=float, default=DEFAULT_TRAY[1])
    parser.add_argument("--skip-reset", action="store_true",
                        help="ne pas recharger S1 (scène déjà en place)")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if GRASP_MODE == "joints":
        vertical_path(args.cube_x, args.cube_y, APPROACH_Z, GRASP_Z_SMALL)
        vertical_path(args.tray_x, args.tray_y, APPROACH_Z, PLACE_Z)
    api = SandboxClient()

    if not api.is_connected():
        print("robot non connecté : vérifie le VPN et l'URL de la sandbox")
        return 1

    if not args.skip_reset:
        print("chargement de S1 (3 cubes + 1 plateau)...")
        api.load_scenario("S1")

    state = api.get_state()
    print(f"pose initiale : {state['pose']['data']}")

    print("\n=== PICK : cube bleu ===")
    trace = execute_pick(api, x=args.cube_x, y=args.cube_y, size="small")
    for entry in trace:
        print(f"  {entry['action']:>8}  {entry['detail']}")

    print("\n=== PLACE : plateau ===")
    trace = execute_place(api, x=args.tray_x, y=args.tray_y)
    for entry in trace:
        print(f"  {entry['action']:>8}  {entry['detail']}")

    print("\n=== HOME ===")
    api.move_pose(x=SAFE_POSE[0], y=SAFE_POSE[1], z=SAFE_POSE[2])
    print("  position de sécurité atteinte")

    final = api.get_state()
    print(f"\npose finale : {final['pose']['data']}")
    print("séquence terminée sans échec MoveIt.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except MotionFailedError as exc:
        print(f"\nÉCHEC du mouvement ({exc.status}) : {exc.error_message}")
        print("stop() déjà envoyé par le contrôleur : rien n'a été enchaîné.")
        sys.exit(1)
    except SafetyError as exc:
        print(f"\nCible refusée avant envoi : {exc}")
        sys.exit(1)
    except SandboxError as exc:
        print(f"\nErreur sandbox : {exc}")
        sys.exit(1)

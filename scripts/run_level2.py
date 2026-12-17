"""Lance S3 ou S4 (rangements) sur la sandbox.

Depuis la racine du dépôt, VPN Tailscale connecté :

    python scripts/run_level2.py S3 --seed 1 --seed 2
    python scripts/run_level2.py S4 --seed 1 --seed 2

L'agent déplace un cube à la fois, réobserve entre deux, puis vérifie tout
le rangement sur une nouvelle image. Le compte-rendu liste les déplacements.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from robot.robot_api import SandboxError  # noqa: E402
from robot.safety import SafetyError  # noqa: E402
from scripts import run_level1  # noqa: E402

if __name__ == "__main__":
    try:
        sys.exit(run_level1.main(choices=("S3", "S4")))
    except (SandboxError, SafetyError, ValueError) as exc:
        print(f"\nscénario interrompu : {exc}")
        sys.exit(1)

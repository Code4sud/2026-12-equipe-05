"""Lance S1 ou S2 sur la sandbox.

Depuis la racine du dépôt, VPN Tailscale connecté :

    python scripts/run_level1.py S1 --seed 1 --seed 2
    python scripts/run_level1.py S2 --seed 1 --seed 2

Le bras est d'abord sorti de l'image pour ne pas cacher les cubes. Le verdict vient
d'une nouvelle image, pas du succès du mouvement.
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.scenarios import format_journal, run_seed
from robot.robot_api import SandboxError
from robot.safety import SafetyError


def parse_args(choices: tuple[str, ...] = ("S1", "S2")) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=choices)
    parser.add_argument("--seed", type=int, action="append", required=True)
    return parser.parse_args()


def main(choices: tuple[str, ...] = ("S1", "S2")) -> int:
    args = parse_args(choices)
    from robot.robot_api import SandboxClient

    api = SandboxClient()
    failed = False
    for seed in args.seed:
        print(f"\n=== {args.scenario}  seed {seed} ===")
        try:
            result, agent = run_seed(api, args.scenario, seed)
        except (SandboxError, SafetyError, TimeoutError) as exc:
            print(f"seed interrompue : {exc}")
            failed = True
            continue
        for line in format_journal(agent):
            print(line)
        print(result.status, "|", result.explanation)
        failed = failed or not result.success
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (SandboxError, SafetyError, ValueError) as exc:
        print(f"\nscénario interrompu : {exc}")
        sys.exit(1)

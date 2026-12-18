"""Lance S5 à S9 sur la sandbox (issues #13 et #14).

Depuis la racine du dépôt, VPN Tailscale connecté :

    python scripts/run_level3.py S5 --seed 1 --seed 3
    python scripts/run_level3.py S8 --seed 1 --consigne "Les rouges sur le bleu et les bleus sur le jaune."
    python scripts/run_level3.py S9 --seed 1 --reponse "Les cubes par couleur."

La sandbox est réinitialisée avant chaque seed : charger un scénario laisse
les objets du précédent sur la table. ``--sans-reset`` l'évite. Le journal
montre la question, la réponse, puis les actions.
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.scenarios import PHRASES, format_journal, reset_sandbox, run_seed  # noqa: E402
from robot.robot_api import SandboxClient, SandboxError  # noqa: E402
from robot.safety import SafetyError  # noqa: E402

CHOICES = ("S5", "S6", "S7", "S8", "S9")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenario", choices=CHOICES)
    parser.add_argument("--seed", type=int, action="append", required=True)
    parser.add_argument("--consigne", help="remplace la consigne type, par exemple les règles de S8")
    parser.add_argument("--reponse", action="append", help="réponse à la question de l'agent, répétable")
    parser.add_argument("--sans-reset", action="store_true", help="ne pas vider la table avant de charger")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    api = SandboxClient(http_timeout=90)
    failed = False
    for seed in args.seed:
        print(f"\n=== {args.scenario}  seed {seed} ===\nconsigne : {args.consigne or PHRASES[args.scenario]}")
        try:
            if not args.sans_reset:
                reset_sandbox(api)
            result, agent = run_seed(api, args.scenario, seed, phrase=args.consigne, replies=args.reponse)
        except (SandboxError, SafetyError, TimeoutError) as exc:
            print(f"seed interrompue : {exc}")
            failed = True
            continue
        for line in format_journal(agent):
            print(line)
        print(result.status, "|", result.clarification_question or result.explanation)
        failed = failed or not result.success
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

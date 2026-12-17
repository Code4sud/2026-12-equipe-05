"""Missions S1 et S2 (issue #11).

Charge un scénario, dégage le bras, exécute la consigne, puis vérifie le
dépôt sur une nouvelle image. Une autre seed change les positions : la
mission relit la scène au lieu d'utiliser des coordonnées fixes.
"""

from __future__ import annotations

from agent.agent import Agent
from agent.models import MissionResult
from agent.perception import CameraSceneObserver
from agent.verifier import verify_deposit
from config.settings import SAFE_POSE


PHRASES = {
    "S1": "Dépose le cube bleu sur le plateau bleu.",
    "S2": "Dépose le grand cube jaune sur le plateau de droite.",
}


class DepositVerifier:
    """Vérificateur branché sur ``verify_deposit``."""

    def verify(self, instruction, scene):
        return verify_deposit(instruction, scene)


def run_seed(api, scenario: str, seed: int, observer=None) -> tuple[MissionResult, Agent]:
    """Charge ``scenario`` avec ``seed``, observe, dépose, vérifie."""
    if scenario not in PHRASES:
        raise ValueError(f"scénario de niveau 1 inconnu : {scenario}")
    api.load_scenario(scenario, seed)
    api.move_pose(x=SAFE_POSE[0], y=SAFE_POSE[1], z=SAFE_POSE[2])
    agent = Agent(
        api=api,
        observer=observer or CameraSceneObserver(api),
        verifier=DepositVerifier(),
    )
    return agent.process_instruction(PHRASES[scenario]), agent


def format_journal(agent: Agent) -> list[str]:
    """Une ligne lisible par appel d'outil."""
    lines = []
    for entry in agent.journal_dicts():
        detail = entry["error"] or _short(entry["result"])
        lines.append(f"{entry['index']:>2}  {entry['name']:<18} {detail}")
    return lines


def _short(result) -> str:
    if not isinstance(result, dict):
        return str(result)
    if "explanation" in result:
        return str(result["explanation"])
    if "objects" in result:
        return f"{len(result['objects'])} objets, {len(result['platforms'])} plateaux"
    if "executed" in result:
        return f"{result['executed']} étapes"
    return str(result)

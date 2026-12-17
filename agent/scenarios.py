"""Missions S1, S2 (issue #11) et S3, S4 (issue #12).

Charge un scénario, dégage le bras, exécute la consigne, puis vérifie le
résultat sur une nouvelle image. Une autre seed change les positions : la
mission relit la scène au lieu d'utiliser des coordonnées fixes.

S3 et S4 sont des rangements : l'agent déplace un cube à la fois et
réobserve entre deux.
"""

from __future__ import annotations

from agent.agent import Agent
from agent.models import MissionResult
from agent.perception import CameraSceneObserver
from robot.robot_api import SandboxError
from robot.robot_controller import clear_view
from verification import GraspChecker, SceneVerifier


PHRASES = {
    "S1": "Dépose le cube bleu sur le plateau bleu.",
    "S2": "Dépose le grand cube jaune sur le plateau de droite.",
    "S3": "Range tous les cubes sur les plateaux de même couleur.",
    "S4": "Mets les grands cubes sur le plateau rouge et les petits sur le bleu.",
}


def run_seed(api, scenario: str, seed: int, observer=None) -> tuple[MissionResult, Agent]:
    """Charge ``scenario`` avec ``seed``, observe, dépose, vérifie."""
    if scenario not in PHRASES:
        raise ValueError(f"scénario non pris en charge : {scenario}")
    if not api.load_scenario(scenario, seed):
        raise SandboxError(f"chargement de {scenario} (seed {seed}) refusé par la sandbox")
    clear_view(api)
    camera = observer or CameraSceneObserver(api)
    agent = Agent(
        api=api,
        observer=camera,
        verifier=SceneVerifier(api),
        grasp_check=GraspChecker(api, camera) if observer is None else None,
    )
    return agent.process_instruction(PHRASES[scenario]), agent


def format_journal(agent: Agent) -> list[str]:
    """Une ligne lisible par appel d'outil."""
    lines = []
    for entry in agent.journal_dicts():
        detail = entry["error"] or _short(entry["result"])
        if entry["name"] == "robot_step":
            args = entry["arguments"]
            statut = "échec" if entry["error"] else "terminé" if "start" in args else "début"
            detail = f"{args['step']} · {args['target']} · {statut}"
            if entry["error"]:
                detail += f" : {entry['error']}"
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

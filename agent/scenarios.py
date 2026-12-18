"""Missions S1, S2 (issue #11), S3, S4 (#12), S5 à S7 (#13), S8 et S9 (#14).

Charge un scénario, dégage le bras, exécute la consigne, puis vérifie le
résultat sur une nouvelle image. Une autre seed change les positions : la
mission relit la scène au lieu d'utiliser des coordonnées fixes.

S3 et S4 sont des rangements : l'agent déplace un cube à la fois et
réobserve entre deux. S7 et S8 suivent la même boucle.

S5 et S6 n'ont pas de plateau : le bon cube doit finir dans la pince.

S9 pose d'abord une question. ``replies`` contient les réponses de
l'utilisateur : aucun mouvement n'a lieu avant la première.
"""

from __future__ import annotations

import time
from collections.abc import Sequence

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
    "S5": "Prends le cube bleu situé le plus près du cube jaune.",
    "S6": "Prends le troisième cube bleu à gauche du dernier jaune.",
    "S7": "Range les petits cubes par couleur, sauf le bleu le plus à droite qui va sur le plateau jaune.",
    # Les règles de S8 sont dans la consigne : ``phrase`` les remplace librement.
    "S8": (
        "Range la scène selon les règles annoncées : chaque cube va sur le plateau de sa couleur, "
        "puis vérifie le résultat."
    ),
    "S9": "Exécute le rangement ; si la consigne est ambiguë, demande une précision avant d'agir.",
}

# Réponses par défaut à la question de l'agent, dans l'ordre.
REPLIES = {"S9": ("Les cubes sur le plateau de leur couleur, laisse les balles en place.",)}


def reset_sandbox(api, timeout: float = 120.0, pause: float = 2.0) -> None:
    """Repart d'une table vide : charger un scénario n'enlève pas les objets du précédent."""
    if not api.reset():
        raise SandboxError("réinitialisation refusée par la sandbox")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if api.is_connected():
                return
        except (SandboxError, OSError):
            pass  # la sandbox redémarre
        time.sleep(pause)
    raise SandboxError(f"sandbox toujours absente {timeout:.0f} s après la réinitialisation")


def run_seed(
    api,
    scenario: str,
    seed: int,
    observer=None,
    *,
    phrase: str | None = None,
    replies: Sequence[str] | None = None,
) -> tuple[MissionResult, Agent]:
    """Charge ``scenario`` avec ``seed``, observe, agit, vérifie.

    ``phrase`` remplace la consigne type. ``replies`` répond aux questions de
    l'agent ; sans réponse restante, la mission s'arrête sur la question.
    """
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
    result = agent.process_instruction(phrase or PHRASES[scenario])
    for reply in REPLIES.get(scenario, ()) if replies is None else replies:
        if result.status != "clarification_needed":
            break
        result = agent.answer(reply)
    return result, agent


def format_journal(agent: Agent) -> list[str]:
    """Une ligne lisible par appel d'outil."""
    lines = []
    for entry in agent.journal_dicts():
        detail = entry["error"] or _short(entry["result"])
        if entry["name"] == "ask_clarification" and not entry["error"]:
            detail = f"question : {entry['arguments']['question']}"
        elif entry["name"] == "user_answer":
            detail = f"réponse : {entry['arguments']['text']}"
        elif entry["name"] == "robot_step":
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

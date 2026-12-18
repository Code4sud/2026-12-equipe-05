"""Survol sans contact des cubes de la scène courante."""
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.models import Point
from agent.perception import CameraSceneObserver
from config.settings import APPROACH_Z, GRIPPER_OPEN, JOINT_NAMES, SAFE_POSE, TOP_DOWN_MAX_RADIUS_M
from robot.kinematics import forward, inverse
from robot.robot_api import SandboxError
from robot.robot_controller import clear_view
from robot.safety import SafetyError, check_workspace
from scripts.essais import (
    ClientEssai, analyser, debloquer, dossier_essai, ecrire_json, exclusivite, photos,
)


def diagnostic(mesures):
    """Distingue un biais dans l'axe de la pince d'un écart croissant avec le rayon."""
    points = []
    for ligne in mesures:
        if not ligne.get("dessus"):
            continue
        p = ligne["cube"]["position"]
        _, rotation = forward({k: ligne["joints"][k] for k in JOINT_NAMES}, frame="sandbox")
        axe = rotation[:2, 0]
        delta = np.array(ligne["dessus"]["delta_xy_mm"])
        points.append((math.hypot(p["x"], p["y"]), np.linalg.norm(delta),
                       delta @ axe / (axe @ axe)))
    if len(points) < 3:
        return "Moins de trois mesures exploitables, diagnostic indéterminé."
    rayons, ecarts, signes = np.array(points).T
    if max(ecarts) < 5:
        return "Écarts inférieurs à 5 mm, aucune correction proposée."
    if abs(np.mean(signes)) > 5 and np.ptp(signes) < 5:
        return (f"Biais de {np.mean(signes):+.1f} mm sur l’axe des mâchoires. "
                "Vérifier OPEN_JAW_OFFSET_M à cette ouverture.")
    if np.ptp(rayons) >= .05 and np.ptp(ecarts) > 5 and np.corrcoef(rayons, ecarts)[0, 1] > .85:
        return "Écart croissant avec la distance, contrôler la calibration sur des poses éloignées."
    return "Écarts non concluants, contrôler les poses et répéter le survol."


def survol(api, dossier):
    mesures = []
    try:
        clear_view(api)
        scene = CameraSceneObserver(api).observe()
        ecrire_json(dossier / "scene.json", scene.model_dump())
        api.move_gripper(GRIPPER_OPEN)
        for cube in scene.objects:
            if cube.type != "cube":
                continue
            ligne = {"cube": cube.model_dump()}
            mesures.append(ligne)
            try:
                if cube.partial or cube.position is None:
                    raise SafetyError("centre incertain")
                x, y, z = check_workspace(cube.position.x, cube.position.y, APPROACH_Z)
                if math.hypot(x, y) > TOP_DOWN_MAX_RADIUS_M:
                    raise SafetyError("cube hors de portée")
                joints = inverse(x, y, z, yaw_deg=cube.yaw_deg)
            except SafetyError as exc:
                ligne["erreur"] = str(exc)
            else:
                ligne["commande"] = joints
                api.move_joints(**joints)
                ligne.update(photos(api, dossier, cube.id))
                analyser(dossier, ligne, cube, Point(x=x, y=y, z=z))
            print(cube.id, ligne.get("erreur") or ligne.get("dessus"),
                  "caméra pince (px)", ligne.get("cube_camera_pince_px"), flush=True)
            ecrire_json(dossier / "mesures.json", mesures)
            if api.bloque:
                raise SandboxError("État du bras indisponible.")
    finally:
        conclusion = diagnostic(mesures)
        print(conclusion)
        ecrire_json(dossier / "rapport.json", {"mesures": mesures, "conclusion": conclusion})
        if not api.bloque:
            api.move_pose(*SAFE_POSE)
    return mesures


def main():
    with exclusivite() as mission:
        api = ClientEssai(http_timeout=90)
        try:
            mesures = survol(api, dossier_essai("survol"))
        finally:
            if api.bloque:
                debloquer(api, mission.get("scenario"), mission.get("seed"))
    return int(not mesures or any(not ligne.get("dessus") for ligne in mesures))


if __name__ == "__main__":
    sys.exit(main())

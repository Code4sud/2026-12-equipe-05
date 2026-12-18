"""Protocole de calibration caméra du dessus → base_link (issue #5).

Deux étapes, depuis la racine du dépôt, sandbox allumée pour la première :

    python scripts/calibrate.py capture calib_runs/2026-12-18
    # ouvrir chaque pN_rgb.png, noter le pixel du bout des mâchoires
    # dans points.json (champ "tip_pixel": [u, v]), puis :
    python scripts/calibrate.py fit calib_runs/2026-12-18/points.json

``capture`` refuse un dossier qui contient déjà ``points.json``, pour ne pas
effacer des pixels notés à la main. Elle envoie le bras sur une grille de poses (assez haute pour ne
pas toucher les cubes), et enregistre pour chacune l'image du dessus et la
pose réellement atteinte (``/state/robot``, pas la cible demandée).

``fit`` ajuste yaw et position de la caméra, affiche l'erreur par point
(cm), sur les points du réglage puis sur chaque point tenu à l'écart, et écrit ``config/calibration.json`` avec ``--write``.
"""

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from vision.calibration import (  # noqa: E402
    DEFAULT_PATH,
    CalibrationPoint,
    fit_calibration,
    held_out_errors,
    load_calibration,
    robot_to_pixel,
)
from vision.vision import decode_depth, depth_at  # noqa: E402

# Grille de poses : x vers l'avant, y à gauche, z au-dessus des cubes.
# Une pose hors de portée est ignorée. Les plus lointaines comptent : ce sont
# elles qui fixent le yaw.
GRID = [
    (x, y, z)
    for z in (0.06, 0.12)
    for x in (0.16, 0.22, 0.28, 0.34)
    for y in (-0.12, 0.0, 0.12)
]
TABLE_Z_M = -0.02


def _wait_ready(api, timeout: float = 120.0) -> bool:
    """Attend un robot connecté et immobile. Faux si la sandbox ne revient pas."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if api.is_connected() and api.is_idle():
                return True
        except Exception:
            pass
        time.sleep(2)
    return False


def capture(out_dir: Path) -> int:
    from robot.robot_api import MotionFailedError, SandboxClient, SandboxError

    points_path = out_dir / "points.json"
    if points_path.exists():
        print(f"{points_path} existe déjà : choisir un autre dossier")
        return 1
    api = SandboxClient()
    if not _wait_ready(api):
        print("sandbox indisponible, aucune pose enregistrée")
        return 1
    # Profondeur de la table sur un coin dégagé : donne la hauteur de la caméra.
    try:
        table = depth_at(decode_depth(api.get_image("top_depth")), 250, 60, radius=10)
    except (SandboxError, ValueError) as exc:
        print(f"profondeur de la table illisible : {exc}")
        return 1
    if table is None:
        print("profondeur de la table vide en (250, 60) : dégager ce coin puis relancer")
        return 1
    out_dir.mkdir(parents=True, exist_ok=True)
    data = {"table_depth_m": table, "table_z_m": TABLE_Z_M, "points": []}
    for i, (x, y, z) in enumerate(GRID):
        # La sandbox renvoie parfois 500 sur /state/robot : on attend qu'elle
        # revienne plutôt que de perdre les poses déjà mesurées.
        if not _wait_ready(api):
            print(f"p{i} : sandbox indisponible, arrêt de la capture")
            break
        try:
            api.move_pose(x, y, z)
            time.sleep(0.5)
            pose = api.get_state()["pose"]["data"]
            image = api.get_image("top_rgb")
        except (MotionFailedError, SandboxError, TimeoutError, ValueError) as exc:
            print(f"p{i} ({x}, {y}, {z}) : ignoré, {exc}")
            continue
        (out_dir / f"p{i}_rgb.png").write_bytes(image)
        data["points"].append(
            {
                "image": f"p{i}_rgb.png",
                "target": [x, y, z],
                "pose": [round(pose[k], 4) for k in ("x", "y", "z")],
                "tip_pixel": None,
            }
        )
        points_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        print(f"p{i} : pose atteinte {data['points'][-1]['pose']}", flush=True)
    print(f"\n{len(data['points'])} poses enregistrées dans {points_path}.")
    print("Renseigner tip_pixel pour au moins trois points non alignés, puis lancer fit.")
    try:
        api.move_pose(0.20, 0.0, 0.22)
    except (SandboxError, TimeoutError) as exc:
        print(f"retour en position de sécurité échoué : {exc}")
    return 0


def fit(points_path: Path, write: bool) -> int:
    data = json.loads(points_path.read_text(encoding="utf-8"))
    rows = [p for p in data["points"] if p.get("tip_pixel")]
    points = [CalibrationPoint(*p["tip_pixel"], *p["pose"]) for p in rows]
    intrinsics = load_calibration().intrinsics
    camera_z = data["table_depth_m"] + data["table_z_m"]
    # Avec la cinématique directe, le point connu est déjà le doigt fixe.
    doigt = data.get("frame") == "sandbox"
    offsets = (0., 0.) if doigt else (0., .15)
    try:
        result = fit_calibration(points, intrinsics, camera_z, tip_offset_range_m=offsets)
    except ValueError as exc:
        print(f"calibration refusée : {exc}")
        return 1
    held_out = [e for e in held_out_errors(points, intrinsics, camera_z, offsets) if e is not None]
    t = result.calibration.translation
    print(f"yaw caméra       : {result.yaw_deg:.2f} degrés")
    print(f"position caméra  : x={t[0]:.4f} y={t[1]:.4f} z={t[2]:.4f} m")
    print(f"décalage pointe  : {result.tip_offset_m * 100:.1f} cm")
    for row, error in zip(rows, result.errors_m):
        print(f"  {row['image']:<12} pose {row['pose']} : écart {error * 100:.2f} cm")
    print(f"erreur max       : {result.max_error_m * 100:.2f} cm (points du réglage, optimiste)")
    if held_out:
        print(f"erreur max       : {max(held_out) * 100:.2f} cm (chaque point tenu à l'écart)")
    u, v, _ = robot_to_pixel(0.0, 0.0, 0.0, result.calibration)
    print(f"base_link vu en  : ({u:.0f}, {v:.0f}) px")

    if write:
        config = json.loads(DEFAULT_PATH.read_text(encoding="utf-8"))
        cle = "extrinsics" if doigt else "pose_extrinsics"
        config.setdefault(cle, {})["yaw_deg"] = result.yaw_deg
        config[cle]["camera_position_m"] = [round(float(c), 4) for c in t]
        if not doigt:
            config["tip_offset_m"] = result.tip_offset_m
        erreurs = config if doigt else config[cle]
        erreurs["residual_max_m"] = round(result.max_error_m, 4)
        erreurs["held_out_max_m"] = round(max(held_out), 4) if held_out else None
        DEFAULT_PATH.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"\nécrit : {DEFAULT_PATH}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    cap = sub.add_parser("capture", help="bouger le bras et enregistrer images + poses")
    cap.add_argument("out_dir", type=Path)
    fit_cmd = sub.add_parser("fit", help="ajuster la calibration sur points.json")
    fit_cmd.add_argument("points", type=Path)
    fit_cmd.add_argument("--write", action="store_true", help="écrire config/calibration.json")
    args = parser.parse_args()
    if args.command == "capture":
        return capture(args.out_dir)
    return fit(args.points, args.write)


if __name__ == "__main__":
    sys.exit(main())

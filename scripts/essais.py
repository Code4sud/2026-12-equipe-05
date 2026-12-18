"""Accès exclusif à la sandbox et traces communes au banc et aux survols."""

import fcntl
import json
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import requests

from robot.robot_api import SandboxClient, SandboxError

DOSSIER = Path(__file__).resolve().parents[1] / "logs" / "banc"


def verifier_demo(obligatoire=True):
    """Refuse si la démo occupe le bras. Démo éteinte : erreur, sauf si ``obligatoire`` est faux."""
    try:
        reponse = requests.get("http://127.0.0.1:8791/ui/state", timeout=5)
    except requests.ConnectionError:
        if obligatoire:
            raise
        return None
    reponse.raise_for_status()
    mission = reponse.json()["mission"]
    if mission["running"] is not False or mission.get("loading"):
        raise RuntimeError("Démo occupée, essai interrompu.")
    return mission


@contextmanager
def exclusivite(demo_obligatoire=True):
    DOSSIER.mkdir(parents=True, exist_ok=True)
    with (DOSSIER / ".verrou").open("a") as fichier:
        try:
            fcntl.flock(fichier, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Un autre essai utilise déjà la sandbox.") from None
        yield verifier_demo() if demo_obligatoire else verifier_demo(False)


class ClientEssai(SandboxClient):
    """Refuse les ordres si la démo a pris la main depuis le début de l'essai."""

    cause_blocage = None
    demo_obligatoire = True

    @property
    def bloque(self):
        return self.cause_blocage is not None

    def get_state(self):
        try:
            return super().get_state()
        except SandboxError as exc:
            if exc.status_code != 500:
                raise
        try:
            return super().get_state()
        except SandboxError as exc:
            if exc.status_code == 500 and not self.bloque:
                self.cause_blocage = "Deux erreurs HTTP 500 consécutives sur /state/robot."
            raise

    def _request(self, method, path, **kwargs):
        if method == "POST":
            verifier_demo() if self.demo_obligatoire else verifier_demo(False)
            if self.bloque and path.startswith("/move/") and path != "/move/stop":
                raise SandboxError("Bras bloqué, reset nécessaire.")
        try:
            reponse = super()._request(method, path, **kwargs)
        except SandboxError as exc:
            if path.startswith("/move/") and "START_STATE_INVALID" in str(exc):
                self.cause_blocage = "MoveIt a refusé la position initiale (START_STATE_INVALID)."
            raise
        if path.startswith("/move/") and "START_STATE_INVALID" in reponse.text:
            self.cause_blocage = "MoveIt a refusé la position initiale (START_STATE_INVALID)."
        return reponse


def dossier_essai(nom):
    chemin = DOSSIER / f"{datetime.now():%Y-%m-%d_%H%M%S_%f}_{nom}"
    chemin.mkdir(parents=True)
    print(chemin, flush=True)
    return chemin


def ecrire_json(chemin, donnees):
    chemin.write_text(json.dumps(donnees, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def photos(api, dossier, nom):
    capture = {"nom": nom, "images": {}}
    for vue in ("top_rgb", "gripper_rgb", "top_depth"):
        try:
            chemin = dossier / f"{nom}_{vue}.png"
            chemin.write_bytes(api.get_image(vue))
            capture["images"][vue] = chemin.name
        except (SandboxError, OSError) as exc:
            capture.setdefault("erreurs", []).append(f"{vue} : {exc}")
    try:
        capture["joints"] = api.get_state()["joints"]["data"]
    except SandboxError as exc:
        capture.setdefault("erreurs", []).append(str(exc))
    return capture


def charger(api, scenario, seed):
    if not api.load_scenario(scenario, seed):
        raise SandboxError(f"Chargement refusé pour {scenario}, seed {seed}.")


def debloquer(api, scenario, seed):
    """Un seul reset, suivi du rechargement de la même scène."""
    import time

    print("Bras bloqué, réinitialisation de la sandbox.", flush=True)
    if not api.reset():
        raise SandboxError("Réinitialisation refusée.")
    limite = time.monotonic() + 120
    while time.monotonic() < limite:
        try:
            if api.is_connected():
                api.cause_blocage = None
                break
        except SandboxError:
            pass
        time.sleep(2)
    else:
        raise SandboxError("Sandbox indisponible après le reset.")
    if scenario is not None:
        charger(api, scenario, seed)


def analyser(dossier, capture, cube, cible):
    import cv2
    from robot.safety import SafetyError
    from vision.calibration import load_calibration
    from vision.mesures import annoter, decalage_camera_pince

    images = capture["images"]
    if "gripper_rgb" in images and cube.color:
        pince = cv2.imread(str(dossier / images["gripper_rgb"]))
        if pince is not None:
            capture["cube_camera_pince_px"] = decalage_camera_pince(pince, cube.color)
    if "top_rgb" in images:
        dessus = cv2.imread(str(dossier / images["top_rgb"]))
        if dessus is None:
            capture.setdefault("erreurs", []).append("Image du dessus illisible.")
            return
        profondeur = (cv2.imread(str(dossier / images["top_depth"]), -1)
                      if "top_depth" in images else None)
        try:
            capture["dessus"] = annoter(dessus, profondeur, capture.get("joints"), cube, cible, load_calibration())
        except (SafetyError, ValueError, KeyError, cv2.error, OSError) as exc:
            capture.setdefault("erreurs", []).append(f"Mesure indisponible : {exc}")
        images["annotee"] = capture["nom"] + "_annotee.png"
        cv2.imwrite(str(dossier / images["annotee"]), dessus)
